"""Shared pydantic models for the user's inputs (profile, constraints, answers,
skill catalog, settings, companies) and small runtime types.

The `*.example.yaml` templates contain `TODO` placeholders; the schemas accept them
so the examples validate, and `todo_paths()` lists what the user still has to fill.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TODO = "TODO"
Level = Literal["expert", "working", "familiar"]
Have = Literal["in_profile", "expert", "working", "familiar", "no"]

_DATE_RE = re.compile(r"^(\d{4})(-(0[1-9]|1[0-2]))?$")


def is_todo(value: Any) -> bool:
    return isinstance(value, str) and value.strip().upper().startswith(TODO)


def todo_paths(data: Any, prefix: str = "") -> list[str]:
    """Paths of every value that is still a TODO placeholder."""
    found: list[str] = []
    if isinstance(data, BaseModel):
        data = data.model_dump()
    if isinstance(data, dict):
        for key, value in data.items():
            found += todo_paths(value, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(data, list):
        for i, value in enumerate(data):
            found += todo_paths(value, f"{prefix}[{i}]")
    elif is_todo(data):
        found.append(prefix)
    return found


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


# ---------------------------------------------------------------- master profile


class Contact(Strict):
    name: str
    email: str
    phone: str
    location: str
    linkedin: str | None = None
    github: str | None = None
    portfolio: str | None = None


class Fact(Strict):
    id: str
    text: str


class Bullet(Strict):
    id: str
    text: str
    skills: list[str] = Field(default_factory=list)


def _check_date(value: Any) -> str:
    if value is None:
        return "present"
    text = str(value).strip()
    if is_todo(text) or text.lower() == "present" or _DATE_RE.match(text):
        return text.lower() if text.lower() == "present" else text
    raise ValueError(f"date must be YYYY-MM, YYYY or 'present', got {value!r}")


class Work(Strict):
    id: str
    company: str
    title: str
    start: str
    end: str = "present"
    location: str | None = None
    bullets: list[Bullet] = Field(default_factory=list)

    _v_start = field_validator("start", mode="before")(_check_date)
    _v_end = field_validator("end", mode="before")(_check_date)


class Project(Strict):
    id: str
    name: str
    period: str | None = None
    kind: str | None = None          # personal | work | coursework | shadow
    bullets: list[Bullet] = Field(default_factory=list)

    @field_validator("period", mode="before")
    @classmethod
    def _period_str(cls, value: Any) -> Any:
        return None if value is None else str(value)


class Skill(Strict):
    key: str
    name: str
    level: Level
    evidence: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    category: str | None = None
    # set when merged from the skill catalog: listed by the user, no bullet proves it
    attested: bool = False


class Education(Strict):
    institution: str
    degree: str
    start: int | str | None = None
    end: int | str | None = None
    location: str | None = None


class Certification(Strict):
    name: str
    issuer: str | None = None
    year: int | str | None = None


class MasterProfile(Strict):
    contact: Contact
    summary_facts: list[Fact] = Field(default_factory=list)
    work_history: list[Work] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    skills: list[Skill] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_ids(self) -> MasterProfile:
        ids: list[str] = [f.id for f in self.summary_facts]
        for w in self.work_history:
            ids.append(w.id)
            ids += [b.id for b in w.bullets]
        for p in self.projects:
            ids.append(p.id)
            ids += [b.id for b in p.bullets]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate ids in master profile: {', '.join(dupes)}")
        keys = [s.key for s in self.skills]
        dup_keys = sorted({k for k in keys if keys.count(k) > 1})
        if dup_keys:
            raise ValueError(f"duplicate skill keys: {', '.join(dup_keys)}")
        bullet_ids = set(self.bullet_map())
        for s in self.skills:
            bad = [e for e in s.evidence if e not in bullet_ids]
            if bad:
                raise ValueError(f"skill '{s.key}' evidence points to unknown bullet ids: {bad}")
            if s.level in ("expert", "working") and not s.evidence and not s.attested:
                raise ValueError(
                    f"skill '{s.key}' is {s.level} but has no evidence bullet ids; add evidence"
                    " or mark it 'familiar' (or list it in skill_catalog.yaml as self-attested)"
                )
        known = set(keys)
        for bid, bullet in self.bullet_map().items():
            unknown = [k for k in bullet.skills if k not in known]
            if unknown:
                raise ValueError(f"bullet '{bid}' uses skills not defined in skills: {unknown}")
        return self

    # --- lookups
    def bullet_map(self) -> dict[str, Bullet]:
        out: dict[str, Bullet] = {}
        for w in self.work_history:
            for b in w.bullets:
                out[b.id] = b
        for p in self.projects:
            for b in p.bullets:
                out[b.id] = b
        return out

    def bullet_owner(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for w in self.work_history:
            for b in w.bullets:
                out[b.id] = w.id
        for p in self.projects:
            for b in p.bullets:
                out[b.id] = p.id
        return out

    def skill_map(self) -> dict[str, Skill]:
        return {s.key: s for s in self.skills}

    def fact_map(self) -> dict[str, Fact]:
        return {f.id: f for f in self.summary_facts}

    def work_map(self) -> dict[str, Work]:
        return {w.id: w for w in self.work_history}

    def project_map(self) -> dict[str, Project]:
        return {p.id: p for p in self.projects}

    def all_ids(self) -> set[str]:
        ids = set(self.fact_map()) | set(self.work_map()) | set(self.project_map())
        return ids | set(self.bullet_map())


# ---------------------------------------------------------------- skill catalog


class CatalogEntry(Strict):
    key: str
    name: str
    have: Have | None = None
    aliases: list[str] = Field(default_factory=list)


class SkillCatalog(Strict):
    catalog: dict[str, list[CatalogEntry]] = Field(default_factory=dict)

    def entries(self) -> list[tuple[str, CatalogEntry]]:
        return [(cat, e) for cat, items in self.catalog.items() for e in items]

    def by_key(self) -> dict[str, tuple[str, CatalogEntry]]:
        return {e.key: (cat, e) for cat, e in self.entries()}


# ---------------------------------------------------------------- constraints


class Experience(Loose):
    total_years: float | str | None = None
    skip_if_required_years_below: float | str | None = None
    skip_if_required_years_above: float | str | None = None


class Locations(Loose):
    india_any_city: bool = True
    remote_india_eligible: bool = True
    abroad_requires_visa: bool = True
    preferred_cities: list[str] = Field(default_factory=list)


class Salary(Loose):
    skip_if_stated_max_below_lpa: float | None = None


class Constraints(Loose):
    protected: list[str] = Field(default_factory=list)
    experience: Experience = Field(default_factory=Experience)
    locations: Locations = Field(default_factory=Locations)
    target_titles: list[str] = Field(default_factory=list)
    dealbreakers: list[str] = Field(default_factory=list)
    blocked_companies: list[str] = Field(default_factory=list)
    fit_threshold: float = 0.80
    salary: Salary = Field(default_factory=Salary)

    @field_validator("dealbreakers", "blocked_companies", "target_titles", mode="before")
    @classmethod
    def _none_list(cls, value: Any) -> Any:
        return [] if value is None else value

    def active_dealbreakers(self) -> list[str]:
        return [d for d in self.dealbreakers if d and not is_todo(d)]


def as_number(value: Any) -> float | None:
    if value is None or is_todo(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- answers


class Answers(Loose):
    notice_period_days: int | str | None = None
    current_ctc_lpa: float | str | None = None
    expected_ctc_lpa: float | str | None = None
    total_experience_years: float | str | None = None
    work_authorization: dict[str, str] = Field(default_factory=dict)
    willing_to_relocate_within_india: bool | str | None = None
    preferred_work_modes: list[str] = Field(default_factory=list)
    earliest_start: str | None = None
    links: dict[str, str | None] = Field(default_factory=dict)
    demographics: dict[str, str] = Field(default_factory=dict)
    how_did_you_hear: str | None = None
    # tick "I agree to the privacy policy" boxes on company forms (you still see them in
    # dry_run / supervised mode before anything is sent)
    consent_to_privacy_policies: bool = False
    standard_answers: dict[str, str | None] = Field(default_factory=dict)


# ---------------------------------------------------------------- settings

Provider = Literal["openrouter", "anthropic", "openai"]
PROVIDERS: tuple[str, ...] = ("openrouter", "anthropic", "openai")


class ModelChoice(Strict):
    provider: Provider
    model: str


class TailorSettings(Loose):
    max_skills: int = 14
    max_skill_lines: int = 5
    max_keyword_repeats: int = 2
    max_pages: int = 2
    max_bullets_per_role: int = 5
    max_projects: int = 2
    max_summary_facts: int = 2
    role_format: str = "{title}, {company} | {start} - {end}"
    date_format: str = "%b %Y"
    max_critic_revisions: int = 2


class ApplySettings(Loose):
    default_mode: Literal["dry_run", "supervised", "auto"] = "dry_run"
    promote_after_clean_approvals: int = 25
    demote_on_any_error_or_edit: bool = True
    min_seconds_between_submissions_per_domain: int = 60
    answer_confidence_threshold: float = 0.7
    # true: only resumes you approved in `jh ui` (Review) are used for applications
    require_resume_approval: bool = False
    # true: OpenRig runtime seats (env JH_SEAT) may submit on company forms whose adapter has
    # earned `auto` mode. Off by default: seats only ever do dry runs.
    agent_submit: bool = False


class FitSettings(Loose):
    # jobs whose deterministic keyword score is below this are archived without an LLM call
    min_keyword_score: float = 0.25
    max_jd_chars: int = 6000


DEFAULT_API_CAPS = {"adzuna": 10, "serpapi": 8, "jsearch": 6, "apify": 1}

# Naukri through Apify (tested 3 Oct 2026): ~$0.003 per detailed job, minimum 50 jobs per run, so
# about $0.15 per run; with the default cap of 1 run/day that stays inside the $5/month free credit.
DEFAULT_APIFY_RUNS = [{
    "name": "naukri",
    "actor": "muhammetakkurtt~naukri-job-scraper",
    "input": {"jobBoard": "naukri", "keyword": "analytics", "maxJobs": 50, "fetchDetails": True},
    "fields": {"title": "jobDetails.title", "company": "jobDetails.companyDetail.name",
               "location": "jobDetails.locations[].label",
               "description": "jobDetails.description", "url": "jobDetails.staticUrl",
               "apply_url": "jobDetails.applyRedirectUrl", "posted_at": "jobDetails.createdDate"},
}]


class DiscoverySettings(Loose):
    companies_file: str = "config/companies.yaml"
    mail_import_dir: str = "data/mail-import"
    # sign-off targets for `jh discover report` (DISCOVERY-PLAN.md section 2)
    target_relevant_per_week: int = 100
    target_full_jd_share: float = 0.8
    # Workday / SmartRecruiters / JSON-LD read one page per job: keep only postings whose
    # location contains one of these words, at most this many per company per run, paced
    location_keywords: list[str] = Field(
        default_factory=lambda: ["bangalore", "bengaluru", "india", "remote"])
    max_jobs_per_company: int = 200
    request_delay_seconds: float = 0.3
    # `jh companies suggest`: add a suggested board automatically once it had this many jobs
    # (0 = always ask)
    auto_approve_min_jobs: int = 0
    # job-search APIs (`jh discover apis`); keys live in .env. Empty queries = your target_titles
    queries: list[str] = Field(default_factory=list)
    adzuna_where: str = "Bangalore"
    serpapi_location: str = "Bangalore, Karnataka, India"
    jsearch_where: str = "Bangalore"
    # calls per API per day (free tiers: Adzuna 250/day, SerpApi 250/month, JSearch 200/month,
    # Apify $5/month)
    # Adzuna gives snippets only, so it stays low (user decision, 3 Oct 2026). Caps you set are
    # merged over these defaults; 0 turns a source off.
    api_daily_caps: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_API_CAPS))
    # Apify actors to run: [{name, actor, input: {...}, fields: {title: ..., company: ...}}].
    # Default: the Naukri run above. `apify_runs: []` in settings turns it off.
    apify_runs: list[dict] = Field(default_factory=lambda: [dict(r) for r in DEFAULT_APIFY_RUNS])


class Settings(Loose):
    budgets_usd: dict[Provider, float] = Field(default_factory=dict)
    models: dict[str, ModelChoice] = Field(default_factory=dict)
    tailor: TailorSettings = Field(default_factory=TailorSettings)
    fit: FitSettings = Field(default_factory=FitSettings)
    apply: ApplySettings = Field(default_factory=ApplySettings)
    discovery: DiscoverySettings = Field(default_factory=DiscoverySettings)
    libreoffice_path: str | None = None

    def model_for(self, task: str) -> ModelChoice:
        if task not in self.models:
            raise KeyError(f"no model configured for task '{task}' in config/settings.yaml")
        return self.models[task]


# ---------------------------------------------------------------- companies

Ats = Literal["greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "workday",
              "jsonld"]


class Company(Strict):
    name: str
    ats: Ats
    board: str
    careers_url: str | None = None


class Companies(Strict):
    companies: list[Company] = Field(default_factory=list)
