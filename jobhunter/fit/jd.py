"""Deterministic facts pulled from a JD: required years, stated salary, location class,
visa requirement, must-have vs nice-to-have skills."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobhunter.skills import Vocabulary

INDIA_PLACES = [
    "india", "bangalore", "bengaluru", "mumbai", "pune", "hyderabad", "chennai", "delhi",
    "new delhi", "ncr", "gurgaon", "gurugram", "noida", "kolkata", "ahmedabad", "kochi", "cochin",
    "thrissur", "trivandrum", "thiruvananthapuram", "jaipur", "chandigarh", "indore", "coimbatore",
    "mysore", "mysuru", "vadodara", "nagpur", "bhubaneswar", "lucknow", "visakhapatnam", "goa",
    "mohali", "surat",
]
FOREIGN_PLACES = [
    "united states", "usa", "u.s.", "us only", "us-based", "us based", "united kingdom", "uk",
    "london", "germany", "berlin", "munich", "canada", "toronto", "vancouver", "singapore",
    "dubai", "uae", "abu dhabi", "europe", "emea", "australia", "sydney", "melbourne",
    "san francisco", "new york", "seattle", "austin", "boston", "chicago", "amsterdam",
    "netherlands", "ireland", "dublin", "paris", "france", "spain", "poland", "japan", "tokyo",
    "latam", "mexico", "brazil", "israel", "tel aviv", "switzerland", "zurich", "sweden",
    "philippines", "vietnam", "malaysia", "indonesia", "saudi", "qatar",
]
GLOBAL_REMOTE = re.compile(r"\b(anywhere|worldwide|global(ly)?|any location|apac|asia)\b", re.I)
REMOTE_RE = re.compile(r"\b(remote|work from home|wfh|fully distributed)\b", re.I)
VISA_RE = re.compile(
    r"(must be (legally )?(authori[sz]ed|eligible) to work in (the )?(us|u\.s\.|united states|uk|"
    r"united kingdom|canada|eu|europe|australia|germany|singapore)|"
    r"(visa )?sponsorship (is )?(not |un)available|no (visa )?sponsorship|"
    r"(us|u\.s\.) citizens? (only|required)|green card|security clearance|right to work in the uk)",
    re.I,
)
NICE_HEADER = re.compile(
    r"^\W*(nice[- ]to[- ]haves?|preferred|bonus( points)?|good to have|plus(es)?|"
    r"preferred qualifications|desirable|would be (a )?plus)\b", re.I)
REQ_HEADER = re.compile(
    r"^\W*(requirements|required|must[- ]haves?|what you('ll)? need|qualifications|"
    r"minimum qualifications|who you are|you have|skills|what we('re)? looking for|"
    r"responsibilities|about the role|the role)\b", re.I)
NICE_INLINE = re.compile(r"\b(is a plus|a plus|nice to have|good to have|bonus|preferred|"
                         r"desirable|advantage|familiarity with)\b", re.I)


def _has_place(text: str, places: list[str]) -> bool:
    low = f" {text.lower()} "
    for place in places:
        if re.search(rf"(?<![a-z]){re.escape(place)}(?![a-z])", low):
            return True
    return False


def required_years(text: str) -> tuple[float | None, float | None]:
    """(min, max) years of experience the JD asks for; None when not stated."""
    if not text:
        return None, None
    mins: list[float] = []
    maxs: list[float] = []
    yrs = r"(?:years?|yrs?)"
    for m in re.finditer(rf"(\d{{1,2}}(?:\.\d)?)\s*(?:-|–|to)\s*(\d{{1,2}})\s*\+?\s*{yrs}", text, re.I):
        lo, hi = float(m.group(1)), float(m.group(2))
        if lo <= hi <= 30:
            mins.append(lo)
            maxs.append(hi)
    for m in re.finditer(rf"(\d{{1,2}}(?:\.\d)?)\s*\+\s*{yrs}", text, re.I):
        mins.append(float(m.group(1)))
    for m in re.finditer(rf"(?:minimum|at least|min\.?|over|more than)\s*(?:of\s*)?(\d{{1,2}})\s*"
                         rf"\+?\s*{yrs}", text, re.I):
        mins.append(float(m.group(1)))
    for m in re.finditer(rf"(?<![\d\-–])(\d{{1,2}})\s*{yrs}(?:'|’)?\s*(?:of\s+)?(?:\w+\s+){{0,3}}"
                         rf"(?:experience|exp\b)", text, re.I):
        mins.append(float(m.group(1)))
    mins = [m for m in mins if 0 < m <= 30]
    return (max(mins) if mins else None), (max(maxs) if maxs else None)


def _lakh(value: str, unit: str | None) -> float:
    number = float(value.replace(",", ""))
    if unit and unit.lower().startswith(("cr", "crore")):
        return number * 100
    if number >= 100000:
        return number / 100000
    return number


def stated_salary_lpa(text: str) -> tuple[float | None, float | None]:
    """(min, max) salary in lakhs per annum (INR only). None when not stated."""
    if not text:
        return None, None
    cur = r"(?:inr|₹|rs\.?)?\s*"
    num = r"(\d[\d,]*(?:\.\d+)?)"
    unit = r"\s*(l\b|lakhs?|lacs?|lpa|cr\b|crores?)?"
    rng = re.compile(rf"{cur}{num}{unit}\s*(?:-|–|to)\s*{cur}{num}\s*(l\b|lakhs?|lacs?|lpa|cr\b|"
                     rf"crores?)(?:\s*(?:per annum|p\.?a\.?|/yr|a year))?", re.I)
    m = rng.search(text)
    if m:
        u2 = m.group(4)
        lo, hi = _lakh(m.group(1), m.group(2) or u2), _lakh(m.group(3), u2)
        if 0 < lo <= hi < 1000:
            return lo, hi
    big = re.search(r"(?:inr|₹|rs\.?)\s*(\d{1,3}(?:,\d{2,3})+)\s*(?:-|–|to)\s*(?:inr|₹|rs\.?)?\s*"
                    r"(\d{1,3}(?:,\d{2,3})+)", text, re.I)
    if big:
        lo, hi = _lakh(big.group(1), None), _lakh(big.group(2), None)
        if 0 < lo <= hi < 1000:
            return lo, hi
    upto = re.search(rf"(?:up to|upto|max(?:imum)?)\s*{cur}{num}\s*(l\b|lakhs?|lacs?|lpa|cr\b)", text,
                     re.I)
    if upto:
        return None, _lakh(upto.group(1), upto.group(2))
    return None, None


def location_class(location: str | None, description: str | None, remote: bool) -> str:
    """india | remote_india | remote_global | abroad | unknown"""
    loc = location or ""
    desc = (description or "")[:4000]
    is_remote = remote or bool(REMOTE_RE.search(loc))
    if _has_place(loc, INDIA_PLACES):
        return "remote_india" if is_remote else "india"
    if _has_place(loc, FOREIGN_PLACES):
        return "abroad"
    if is_remote:
        if re.search(r"\bindia\b", desc, re.I):
            return "remote_india"
        if GLOBAL_REMOTE.search(loc) or GLOBAL_REMOTE.search(desc[:1500]):
            return "remote_global"
        if _has_place(desc[:1500], FOREIGN_PLACES) and VISA_RE.search(desc):
            return "abroad"
        return "remote_global"
    if _has_place(desc[:1500], INDIA_PLACES):
        return "india"
    if _has_place(desc[:1500], FOREIGN_PLACES):
        return "abroad"
    return "unknown"


def needs_foreign_work_auth(description: str | None) -> bool:
    return bool(VISA_RE.search(description or ""))


@dataclass
class JdSkills:
    must: list[str] = field(default_factory=list)
    nice: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)


def split_skills(text: str, vocab: Vocabulary) -> JdSkills:
    """Skills the JD mentions, split into must-have and nice-to-have, in order of weight."""
    out = JdSkills()
    section = "must"
    must: dict[str, int] = {}
    nice: dict[str, int] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if NICE_HEADER.match(line) and len(line) < 80:
            section = "nice"
        elif REQ_HEADER.match(line) and len(line) < 80:
            section = "must"
        for sentence in re.split(r"(?<=[.;])\s+", line):
            found = vocab.find(sentence)
            target = nice if (section == "nice" or NICE_INLINE.search(sentence)) else must
            for key, n in found.items():
                target[key] = target.get(key, 0) + n
                out.counts[key] = out.counts.get(key, 0) + n
    out.must = sorted(must, key=lambda k: -must[k])
    out.nice = [k for k in sorted(nice, key=lambda k: -nice[k]) if k not in must]
    return out
