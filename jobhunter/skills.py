"""Skill vocabulary: find skills in text (JDs, bullets, rendered resumes), group them,
and know which tools are close real equivalents (gap-based matching).

Vocabulary = default catalog (jobhunter/data/skill_catalog.yaml) + the user's
profile/skill_catalog.yaml + skills in the master profile.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources

import yaml

from jobhunter.models import MasterProfile, SkillCatalog

# Groups of interchangeable tools. If a JD asks for one and the profile has another
# from the same group, the one we have may be featured and the gap is recorded.
EQUIVALENT_GROUPS: list[set[str]] = [
    {"airflow", "dagster", "prefect", "kestra", "flyte", "argo"},
    {"tableau", "power-bi", "looker", "looker-studio", "metabase", "superset", "qlik", "sigma",
     "mode"},
    {"snowflake", "bigquery", "redshift", "synapse", "databricks", "clickhouse"},
    {"aws", "gcp", "azure"},
    {"s3", "gcs", "adls"},
    {"dbt", "sqlmesh", "dataform", "coalesce"},
    {"fivetran", "airbyte", "stitch", "hevo", "meltano", "matillion", "dlt"},
    {"kafka", "kinesis", "pubsub", "event-hubs"},
    {"aws-glue", "azure-data-factory", "dataflow"},
    {"emr", "dataproc", "databricks"},
    {"pandas", "polars"},
    {"pytorch", "tensorflow"},
    {"great-expectations", "soda", "dbt-tests", "elementary"},
    {"postgresql", "mysql", "sql-server", "oracle"},
    {"sagemaker", "vertex-ai", "azure-ml"},
    {"delta-lake", "iceberg", "hudi"},
]


def equivalents(key: str) -> set[str]:
    out: set[str] = set()
    for group in EQUIVALENT_GROUPS:
        if key in group:
            out |= group - {key}
    return out


@lru_cache(maxsize=1)
def default_catalog() -> SkillCatalog:
    text = (resources.files("jobhunter.data") / "skill_catalog.yaml").read_text(encoding="utf-8")
    return SkillCatalog.model_validate(yaml.safe_load(text))


def default_catalog_text() -> str:
    return (resources.files("jobhunter.data") / "skill_catalog.yaml").read_text(encoding="utf-8")


@dataclass
class Term:
    key: str
    text: str
    pattern: re.Pattern[str]


def _clean_terms(name: str, aliases: list[str]) -> list[str]:
    terms: list[str] = []
    base = re.sub(r"\s*\(.*?\)\s*", " ", name).strip()
    for part in [name, base, *base.split(" / "), *aliases]:
        part = part.strip()
        if part and part not in terms:
            terms.append(part)
    return terms


def _compile(term: str) -> re.Pattern[str]:
    flags = 0 if len(term) <= 2 else re.IGNORECASE
    body = re.escape(term).replace(r"\ ", r"[\s\-]+")
    return re.compile(rf"(?<![\w+#/])({body})(?![\w+#]|&)", flags)


@dataclass
class Vocabulary:
    names: dict[str, str] = field(default_factory=dict)
    categories: dict[str, str] = field(default_factory=dict)
    terms: list[Term] = field(default_factory=list)

    def add(self, key: str, name: str, aliases: list[str], category: str | None) -> None:
        if key not in self.names:
            self.names[key] = name
        if category and key not in self.categories:
            self.categories[key] = category
        known = {(t.key, t.text.lower()) for t in self.terms}
        for term in _clean_terms(name, aliases):
            if (key, term.lower()) in known:
                continue
            self.terms.append(Term(key, term, _compile(term)))
        self.terms.sort(key=lambda t: -len(t.text))

    def find(self, text: str) -> dict[str, int]:
        """skill key -> number of mentions (longest match wins on overlaps)."""
        if not text:
            return {}
        taken: list[tuple[int, int]] = []
        counts: dict[str, int] = {}
        for term in self.terms:
            for m in term.pattern.finditer(text):
                s, e = m.span(1)
                if any(s < te and ts < e for ts, te in taken):
                    continue
                taken.append((s, e))
                counts[term.key] = counts.get(term.key, 0) + 1
        return counts

    def mentions(self, text: str) -> set[str]:
        return set(self.find(text))

    def name(self, key: str) -> str:
        return self.names.get(key, key)


def build_vocabulary(profile: MasterProfile | None = None,
                     user_catalog: SkillCatalog | None = None) -> Vocabulary:
    vocab = Vocabulary()
    if profile is not None:
        for s in profile.skills:
            vocab.add(s.key, s.name, s.aliases, s.category)
    for catalog in (user_catalog, default_catalog()):
        if catalog is None:
            continue
        for category, entry in catalog.entries():
            vocab.add(entry.key, entry.name, entry.aliases, category)
    return vocab


CATEGORY_LABELS = {
    "languages": "Languages",
    "cloud": "Cloud",
    "warehouses_lakes": "Warehouses & Databases",
    "ingestion_streaming": "Ingestion & Streaming",
    "transformation_modeling": "Transformation & Modeling",
    "orchestration": "Orchestration",
    "quality_governance": "Data Quality & Governance",
    "bi_semantic": "BI & Visualization",
    "analytics_methods": "Analytics",
    "ml_datascience": "ML & Data Science",
    "genai_llm": "GenAI & LLMs",
    "finance_risk": "Finance & Risk",
    "engineering_practices": "Engineering",
}

# Categories merged when there are too many lines (max_skill_lines).
MERGE_INTO = {
    "orchestration": "Data Engineering",
    "ingestion_streaming": "Data Engineering",
    "transformation_modeling": "Data Engineering",
    "quality_governance": "Data Engineering",
    "warehouses_lakes": "Cloud & Data Platforms",
    "cloud": "Cloud & Data Platforms",
    "ml_datascience": "ML & AI",
    "genai_llm": "ML & AI",
    "analytics_methods": "Analytics & Domain",
    "finance_risk": "Analytics & Domain",
    "engineering_practices": "Engineering",
    "bi_semantic": "BI & Visualization",
    "languages": "Languages",
}


def group_skills(keys: list[str], vocab: Vocabulary, max_lines: int) -> list[tuple[str, list[str]]]:
    """Group ordered skill keys into at most `max_lines` labeled lines, keeping order."""

    def label(key: str, merged: bool) -> str:
        cat = vocab.categories.get(key, "")
        if merged:
            return MERGE_INTO.get(cat, "Other")
        return CATEGORY_LABELS.get(cat, "Other")

    for merged in (False, True):
        lines: dict[str, list[str]] = {}
        for key in keys:
            lines.setdefault(label(key, merged), []).append(key)
        if len(lines) <= max_lines:
            return list(lines.items())
    items = list(lines.items())
    head, tail = items[: max_lines - 1], items[max_lines - 1 :]
    rest = [k for _, ks in tail for k in ks]
    return head + [("Other", rest)]
