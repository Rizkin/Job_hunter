"""Everything a pipeline command needs, loaded once (and failing clearly if missing)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from jobhunter import db
from jobhunter.config import (
    load_catalog,
    load_constraints,
    load_master_profile,
    load_settings,
    merge_catalog,
)
from jobhunter.llm import LLMClient
from jobhunter.models import Constraints, MasterProfile, Settings, SkillCatalog
from jobhunter.skills import Vocabulary, build_vocabulary


@dataclass
class Ctx:
    conn: sqlite3.Connection
    profile: MasterProfile          # master profile + self-attested catalog skills
    raw_profile: MasterProfile      # master profile only (protected fields source)
    constraints: Constraints
    settings: Settings
    catalog: SkillCatalog
    vocab: Vocabulary
    client: LLMClient


def load_ctx(home: Path | None = None, conn: sqlite3.Connection | None = None,
             profile_home: Path | None = None) -> Ctx:
    settings = load_settings(home)
    raw = load_master_profile(profile_home or home)
    catalog = load_catalog(profile_home or home)
    profile = merge_catalog(raw, catalog)
    constraints = load_constraints(profile_home or home)
    connection = conn or db.connect()
    vocab = build_vocabulary(profile, catalog)
    return Ctx(connection, profile, raw, constraints, settings, catalog, vocab,
               LLMClient(settings, connection))
