"""Prompt templates (plain text files next to this module)."""

from __future__ import annotations

from importlib import resources


def load(name: str) -> str:
    return (resources.files("jobhunter.prompts") / f"{name}.md").read_text(encoding="utf-8")
