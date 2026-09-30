"""Deterministic prefilter (no LLM): location / remote eligibility and visa, years of
experience range, dealbreakers, blocked companies, stated salary."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from jobhunter.discover.normalize import norm_company
from jobhunter.fit.jd import (
    location_class,
    needs_foreign_work_auth,
    required_years,
    stated_salary_lpa,
)
from jobhunter.models import Constraints, as_number


@dataclass
class PrefilterResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)   # why it was skipped
    notes: list[str] = field(default_factory=list)     # informational
    facts: dict[str, Any] = field(default_factory=dict)


def prefilter(company: str, title: str, location: str | None, description: str | None,
              remote: bool, constraints: Constraints) -> PrefilterResult:
    res = PrefilterResult(passed=True)
    text = f"{title}\n{description or ''}"

    blocked = {norm_company(b) for b in constraints.blocked_companies if b}
    if norm_company(company) in blocked:
        res.reasons.append(f"blocked company: {company}")

    for phrase in constraints.active_dealbreakers():
        if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.I):
            res.reasons.append(f"dealbreaker: '{phrase}'")

    loc = location_class(location, description, remote)
    res.facts["location_class"] = loc
    locs = constraints.locations
    if loc == "abroad":
        if locs.abroad_requires_visa:
            res.reasons.append(f"location abroad ({location or 'see JD'}): needs a work visa")
    elif loc == "india" and not locs.india_any_city:
        preferred = [c.lower() for c in locs.preferred_cities]
        if not any(c in (location or "").lower() for c in preferred):
            res.reasons.append(f"city not in preferred_cities: {location}")
    elif loc in ("remote_india", "remote_global"):
        if not locs.remote_india_eligible:
            res.reasons.append("remote roles disabled in constraints")
        if loc == "remote_global" and needs_foreign_work_auth(description):
            res.reasons.append("remote role requires foreign work authorization")
    elif loc == "unknown":
        res.notes.append("location not stated")
    if loc in ("india", "remote_india") and needs_foreign_work_auth(description):
        res.notes.append("JD mentions work authorization; check it is not foreign-only")

    lo, hi = required_years(description or "")
    res.facts["required_years"] = [lo, hi]
    below = as_number(constraints.experience.skip_if_required_years_below)
    above = as_number(constraints.experience.skip_if_required_years_above)
    if lo is not None:
        if below is not None and lo < below and (hi is None or hi <= below):
            res.reasons.append(f"too junior: asks {lo:g}+ years (your floor {below:g})")
        if above is not None and lo > above:
            res.reasons.append(f"too senior: asks {lo:g}+ years (your ceiling {above:g})")
    else:
        res.notes.append("years of experience not stated")

    smin, smax = stated_salary_lpa(description or "")
    res.facts["salary_lpa"] = [smin, smax]
    floor = constraints.salary.skip_if_stated_max_below_lpa
    if floor is not None and smax is not None and smax < floor:
        res.reasons.append(f"salary too low: stated max {smax:g} LPA < floor {floor:g} LPA")

    res.passed = not res.reasons
    return res
