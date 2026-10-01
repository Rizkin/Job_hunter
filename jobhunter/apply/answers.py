"""Decide what to put in each application field.

Order of trust:
1. identity / logistics from answers.yaml and the master profile (contact, CTC, notice...);
2. qualification questions answered strictly from the fact bank (skill level + the dates
   of the roles whose bullets prove it); unprovable -> human queue, never a guess;
3. open questions: a standard answer from answers.yaml, else an LLM draft with a
   confidence score; low confidence -> human queue.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobhunter.llm import LLMClient, LLMError
from jobhunter.models import Answers, MasterProfile, is_todo
from jobhunter.skills import Vocabulary


@dataclass
class FieldInfo:
    idx: int
    tag: str                      # input | select | textarea
    type: str                     # text | email | tel | file | checkbox | radio | select-one ...
    name: str
    label: str
    required: bool
    options: list[str] = field(default_factory=list)
    value: str = ""


def answer_key(label: str) -> str:
    """Key of a form question in `drafted_answers`: "q:" + normalized label (max 80 chars)."""
    return "q:" + _norm(label)[:80]


@dataclass
class Answer:
    value: Any                    # str | bool | Path
    source: str                   # answers.yaml | profile | fact_bank | llm | standard_answer
    confidence: float = 1.0
    note: str = ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+#/ ]", " ", (text or "").lower())).strip()


def _given(value: Any) -> bool:
    return value is not None and value != "" and not is_todo(value)


def _date(value: str) -> dt.date:
    if str(value).lower() == "present":
        return dt.date.today()
    parts = str(value).split("-")
    return dt.date(int(parts[0]), int(parts[1]) if len(parts) > 1 else 1, 1)


def years_with_skill(profile: MasterProfile, key: str) -> float | None:
    """Years of work where a bullet proves the skill (union of role date ranges)."""
    skill = profile.skill_map().get(key)
    if skill is None or not skill.evidence:
        return None
    owner = profile.bullet_owner()
    works = profile.work_map()
    ranges = []
    for bid in skill.evidence:
        w = works.get(owner.get(bid, ""))
        if w is None or is_todo(w.start) or is_todo(w.end):
            continue
        ranges.append((_date(w.start), _date(w.end)))
    if not ranges:
        return None
    ranges.sort()
    total = 0
    cur_start, cur_end = ranges[0]
    for start, end in ranges[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += (cur_end - cur_start).days
            cur_start, cur_end = start, end
    total += (cur_end - cur_start).days
    return round(total / 365.25, 1)


def pick_option(options: list[str], wanted: str | bool) -> str | None:
    """Choose the select/radio option that matches an answer (yes/no aware)."""
    opts = [o for o in options if o.strip() and not re.match(r"^(select|choose|--|please)", o, re.I)]
    if isinstance(wanted, bool):
        yes = r"^\s*(yes|y|true|i do|i am|i will)\b"
        no = r"^\s*(no|n|false|i do not|i don.t|i am not|i will not)\b"
        pat = yes if wanted else no
        return next((o for o in opts if re.search(pat, o, re.I)), None)
    w = _norm(str(wanted))
    for o in opts:
        if _norm(o) == w:
            return o
    for o in opts:
        if w and (w in _norm(o) or _norm(o) in w):
            return o
    return None


DECLINE = re.compile(r"decline|prefer not|don.t wish|do not wish|not to (say|answer|disclose)|"
                     r"rather not", re.I)


@dataclass
class Resolver:
    profile: MasterProfile
    answers: Answers
    vocab: Vocabulary
    resume_path: Path | None
    client: LLMClient | None = None
    job_title: str = ""
    company: str = ""
    job_id: int | None = None
    confidence_threshold: float = 0.7
    conn: Any = None                  # sqlite3 connection: lets the Resolver use drafted_answers

    # ------------------------------------------------------------ helpers
    def _latest_role(self):
        works = sorted(self.profile.work_history, key=lambda w: (str(w.end).lower() == "present",
                                                                 str(w.end), str(w.start)))
        return works[-1] if works else None

    def _names(self) -> tuple[str, str]:
        parts = self.profile.contact.name.split()
        return (parts[0], " ".join(parts[1:])) if parts else ("", "")

    def _link(self, key: str) -> str | None:
        value = (self.answers.links or {}).get(key) or getattr(self.profile.contact, key, None)
        return value if _given(value) else None

    # ------------------------------------------------------------ main
    def resolve(self, f: FieldInfo) -> Answer | None:
        label = _norm(f.label or f.name)
        a = self.answers
        c = self.profile.contact

        if f.type == "file":
            if re.search(r"resume|cv\b|curriculum", label) and self.resume_path:
                return Answer(self.resume_path, "resume_versions")
            return None  # cover letters etc. are for a human
        if f.type == "checkbox" and re.search(r"agree|consent|privacy|terms|acknowledge|certify",
                                              label):
            ok = bool(getattr(a, "consent_to_privacy_policies", False))
            return Answer(True, "answers.yaml") if ok else None

        if f.tag == "textarea":  # free text: standard answers, then an LLM draft
            return self._open_question(f)

        simple: list[tuple[str, Any, str]] = [
            (r"^(first|given) name|^first$", self._names()[0], "profile"),
            (r"^(last|family|sur) ?name|^last$", self._names()[1], "profile"),
            (r"^(full )?name$|^your name|legal name|^name ", c.name, "profile"),
            (r"e ?mail", c.email, "profile"),
            (r"phone|mobile|contact number", c.phone, "profile"),
            (r"linkedin", self._link("linkedin"), "answers.yaml"),
            (r"github", self._link("github"), "answers.yaml"),
            (r"portfolio|website|personal site|blog", self._link("portfolio"), "answers.yaml"),
            (r"^(current )?(location|city)|where are you (based|located)|current address",
             c.location, "profile"),
            (r"current (company|employer)|^company$|^org", getattr(self._latest_role(), "company",
                                                                   None), "profile"),
            (r"current (title|role|designation)|job title", getattr(self._latest_role(), "title",
                                                                     None), "profile"),
            (r"notice period", a.notice_period_days, "answers.yaml"),
            (r"current (ctc|salary|compensation|annual)", a.current_ctc_lpa, "answers.yaml"),
            (r"expected (ctc|salary|compensation)|salary expectation|desired salary",
             a.expected_ctc_lpa, "answers.yaml"),
            (r"total (years|experience)|years of (professional |work |relevant )?experience$|"
             r"how many years of experience do you have$", a.total_experience_years,
             "answers.yaml"),
            (r"earliest start|start date|when can you (start|join)|available to start",
             a.earliest_start, "answers.yaml"),
            (r"how did you hear|\bsource\b|\breferr(?:al|ed|er)\b", a.how_did_you_hear,
             "answers.yaml"),
        ]
        for pattern, value, source in simple:
            if re.search(pattern, label):
                if not _given(value):
                    return None
                if pattern.startswith(r"notice") and isinstance(value, int | float):
                    value = "Immediate" if value == 0 and f.tag != "select" else value
                return self._fit_to_field(f, value, source)

        if re.search(r"relocat", label):
            v = a.willing_to_relocate_within_india
            return self._fit_to_field(f, v, "answers.yaml") if isinstance(v, bool) else None
        if re.search(r"sponsor", label):
            return self._fit_to_field(f, False, "answers.yaml") \
                if (a.work_authorization or {}).get("india") else None
        if re.search(r"authori[sz]ed to work|right to work|work permit|eligible to work", label):
            if re.search(r"\bindia\b", label) or not re.search(
                    r"\b(us|u s|united states|uk|canada|europe|eu|australia|singapore)\b", label):
                return self._fit_to_field(f, True, "answers.yaml") \
                    if (a.work_authorization or {}).get("india") else None
            return self._fit_to_field(f, False, "answers.yaml")
        if re.search(r"gender|race|ethnic|veteran|disabilit|pronoun|sexual orientation", label):
            key = "gender" if "gender" in label else "disability" if "disab" in label else None
            pref = (a.demographics or {}).get(key or "", "prefer_not_to_say")
            if pref in (None, "prefer_not_to_say") or key is None:
                opt = next((o for o in f.options if DECLINE.search(o)), None)
                if opt:
                    return Answer(opt, "answers.yaml")
                return None if f.options else Answer("Prefer not to say", "answers.yaml")
            return self._fit_to_field(f, pref, "answers.yaml")

        qual = self._qualification(f, label)
        if qual is not None:
            return qual
        return self._open_question(f)

    def _fit_to_field(self, f: FieldInfo, value: Any, source: str) -> Answer | None:
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if f.tag == "select" or f.type == "radio":
            chosen = pick_option(f.options, value if isinstance(value, bool) else str(value))
            return Answer(chosen, source) if chosen else None
        if isinstance(value, bool):
            return Answer("Yes" if value else "No", source)
        return Answer(str(value), source)

    def _qualification(self, f: FieldInfo, label: str) -> Answer | None:
        skills = [k for k in self.vocab.mentions(f.label) if k]
        if not skills:
            return None
        key = skills[0]
        have = self.profile.skill_map().get(key)
        if re.search(r"how many years|years of experience (with|in|using)|years (with|in)", label):
            if have is None:
                return self._fit_to_field(f, "0", "fact_bank")
            years = years_with_skill(self.profile, key)
            if years is None:
                return None  # self-attested: no dates prove it -> human decides
            return self._fit_to_field(f, str(int(years)), "fact_bank")
        if re.search(r"^(do|have|are|can) you|experience (with|in|using)|proficien|familiar with|"
                     r"worked with|knowledge of", label):
            if have is None:
                return self._fit_to_field(f, False, "fact_bank")
            if have.level == "familiar" or have.attested:
                return None  # honest answer needs judgment
            return self._fit_to_field(f, True, "fact_bank")
        return None

    def _drafted(self, f: FieldInfo, key: str) -> Answer | None:
        """An answer an OpenRig seat drafted for this job (already fact-checked on submit)."""
        if self.conn is None or self.job_id is None:
            return None
        row = self.conn.execute("SELECT answer, confidence FROM drafted_answers"
                                " WHERE job_id=? AND key=?", (self.job_id, key)).fetchone()
        if row is None:
            return None
        if f.tag == "select" or f.type == "radio":
            fitted = self._fit_to_field(f, row["answer"], "drafted_answers")
            if fitted is None:
                return None
            return Answer(fitted.value, "drafted_answers", float(row["confidence"]),
                          "drafted by seat")
        return Answer(row["answer"], "drafted_answers", float(row["confidence"]),
                      "drafted by seat")

    def _open_question(self, f: FieldInfo) -> Answer | None:
        label = _norm(f.label)
        drafted = self._drafted(f, answer_key(f.label))
        if drafted is not None:
            return drafted
        std = self.answers.standard_answers or {}
        for key, text in std.items():
            words = [w for w in key.split("_") if len(w) > 3]
            if words and all(w in label for w in words):
                if _given(text):
                    return Answer(text, "standard_answer")
                drafted = self._drafted(f, f"std:{key}")
                if drafted is not None:
                    return drafted
        if f.tag != "textarea" or self.client is None:
            return None
        facts = "\n".join(f"- {x.text}" for x in self.profile.summary_facts[:6])
        prompt = (
            "Draft a short, honest answer (max 120 words) to this job application question,"
            " using ONLY the candidate facts. If the facts don't support an answer, say so and"
            " give low confidence.\n"
            f"Job: {self.job_title} at {self.company}\nQuestion: {f.label}\nFacts:\n{facts}\n"
            'Return ONLY JSON: {"answer": "...", "confidence": 0.0-1.0}'
        )

        def fake() -> str:
            return json.dumps({"answer": "", "confidence": 0.0})

        try:
            data = self.client.complete("answers", [{"role": "user", "content": prompt}],
                                        max_tokens=300, json_mode=True, job_id=self.job_id,
                                        fake=fake).json()
        except LLMError:
            return None
        text = str(data.get("answer", "")).strip() if isinstance(data, dict) else ""
        try:
            conf = float(data.get("confidence", 0)) if isinstance(data, dict) else 0.0
        except (TypeError, ValueError):
            conf = 0.0
        if not text:
            return None
        return Answer(text, "llm", conf, "drafted by LLM; review")
