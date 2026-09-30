"""Load and validate the user's files at runtime.

Real files live only on the user's laptop (git-ignored). Each has an `*.example.yaml`
twin. A missing real file raises `ConfigMissing` naming the file and the exact
PowerShell / bash copy command.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from jobhunter import paths
from jobhunter.models import (
    Answers,
    Companies,
    Constraints,
    MasterProfile,
    Settings,
    Skill,
    SkillCatalog,
)

M = TypeVar("M", bound=BaseModel)


class JHError(Exception):
    """An expected, user-fixable error: printed as one clear line."""


class ConfigMissing(JHError):
    pass


class ConfigInvalid(JHError):
    pass


@dataclass(frozen=True)
class FileSpec:
    rel: str
    model: type[BaseModel]
    required: bool = True

    @property
    def example_rel(self) -> str:
        p = Path(self.rel)
        return str(p.with_name(p.stem + ".example" + p.suffix)).replace("\\", "/")


FILES: dict[str, FileSpec] = {
    "master_profile": FileSpec("profile/master_profile.yaml", MasterProfile),
    "constraints": FileSpec("profile/constraints.yaml", Constraints),
    "answers": FileSpec("profile/answers.yaml", Answers),
    "skill_catalog": FileSpec("profile/skill_catalog.yaml", SkillCatalog, required=False),
    "settings": FileSpec("config/settings.yaml", Settings),
    "companies": FileSpec("config/companies.yaml", Companies, required=False),
}


def copy_hint(spec: FileSpec) -> str:
    win_src = spec.example_rel.replace("/", "\\")
    win_dst = spec.rel.replace("/", "\\")
    return (
        f"PowerShell: Copy-Item {win_src} {win_dst}   |   bash: cp {spec.example_rel} {spec.rel}"
        "   (then fill in the TODOs)"
    )


def read_yaml(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_data(model: type[M], data: Any, source: str) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        lines = []
        for err in exc.errors()[:8]:
            loc = ".".join(str(x) for x in err["loc"]) or "(top level)"
            lines.append(f"  - {loc}: {err['msg']}")
        more = "" if len(exc.errors()) <= 8 else f"\n  ... and {len(exc.errors()) - 8} more"
        raise ConfigInvalid(f"{source} is invalid:\n" + "\n".join(lines) + more) from None


def load_file(name: str, home: Path | None = None, example: bool = False) -> BaseModel:
    spec = FILES[name]
    base = home or paths.home()
    rel = spec.example_rel if example else spec.rel
    path = base / rel
    if not path.exists():
        if example:
            raise ConfigMissing(f"example file {rel} is missing from the repo")
        if not spec.required:
            return spec.model()
        raise ConfigMissing(f"Missing {spec.rel} (template: {spec.example_rel}). {copy_hint(spec)}")
    try:
        data = read_yaml(path)
    except yaml.YAMLError as exc:
        raise ConfigInvalid(f"{rel} is not valid YAML: {exc}") from None
    return validate_data(spec.model, data, rel)


def load_master_profile(home: Path | None = None) -> MasterProfile:
    return load_file("master_profile", home)  # type: ignore[return-value]


def load_constraints(home: Path | None = None) -> Constraints:
    return load_file("constraints", home)  # type: ignore[return-value]


def load_answers(home: Path | None = None) -> Answers:
    return load_file("answers", home)  # type: ignore[return-value]


def load_catalog(home: Path | None = None) -> SkillCatalog:
    return load_file("skill_catalog", home)  # type: ignore[return-value]


def load_settings(home: Path | None = None) -> Settings:
    return load_file("settings", home)  # type: ignore[return-value]


def load_companies(home: Path | None = None) -> Companies:
    return load_file("companies", home)  # type: ignore[return-value]


def merge_catalog(profile: MasterProfile, catalog: SkillCatalog) -> MasterProfile:
    """Add catalog skills the user marked `have: expert|working|familiar` as self-attested.

    Self-attested skills have no evidence; they may appear in the skills section, the
    summary and fit scoring, never inside a bullet. Skills already in the profile win.
    `have: no|null|in_profile` never adds anything.
    """
    existing = profile.skill_map()
    added: list[Skill] = []
    for category, entry in catalog.entries():
        if entry.have in ("expert", "working", "familiar"):
            if entry.key in existing:
                skill = existing[entry.key]
                if not skill.aliases and entry.aliases:
                    existing[entry.key] = skill.model_copy(
                        update={"aliases": entry.aliases, "category": skill.category or category}
                    )
                continue
            added.append(
                Skill(key=entry.key, name=entry.name, level=entry.have, evidence=[],
                      aliases=entry.aliases, category=category, attested=True)
            )
        elif entry.key in existing and existing[entry.key].category is None:
            existing[entry.key] = existing[entry.key].model_copy(
                update={"category": category,
                        "aliases": existing[entry.key].aliases or entry.aliases}
            )
    skills = [existing[s.key] for s in profile.skills] + added
    return profile.model_copy(update={"skills": skills})


def load_effective_profile(home: Path | None = None) -> MasterProfile:
    return merge_catalog(load_master_profile(home), load_catalog(home))


# ---------------------------------------------------------------- .env


def load_dotenv(home: Path | None = None) -> dict[str, bool]:
    """Read `.env` into os.environ (existing env wins). Returns key -> present, never values."""
    path = (home or paths.home()) / ".env"
    present: dict[str, bool] = {}
    if not path.exists():
        return present
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        present[key] = bool(value)
        if value and not os.environ.get(key):
            os.environ[key] = value
    return present


def api_key_env(provider: str) -> str:
    return f"JH_{provider.upper()}_API_KEY"


def api_key_present(provider: str) -> bool:
    return bool(os.environ.get(api_key_env(provider)))
