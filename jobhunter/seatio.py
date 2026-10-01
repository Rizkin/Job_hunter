"""Work files exchanged with OpenRig runtime seats (see IMPLEMENTATION-PLAN.md section A).

`jh <step> prepare` writes `<stamp>-<kind>.in.json` under `data/rig-work/<seat>/`; the seat
writes `<stamp>-<kind>.out.json` next to it; `jh <step> submit --file ...` reads it with
`read_out` and writes `<stamp>-<kind>.result.json` with `write_result`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jobhunter import paths
from jobhunter.config import JHError

VERSION = 1


class ContractError(JHError):
    """A seat's file doesn't match the contract (wrong kind or version, bad JSON)."""


def work_dir(seat: str) -> Path:
    path = paths.data_dir() / "rig-work" / seat
    path.mkdir(parents=True, exist_ok=True)
    return path


def stamp() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def seat_name() -> str | None:
    """The runtime seat this process runs as (env `JH_SEAT`), or None for a human."""
    value = os.environ.get("JH_SEAT", "").strip().lower()
    return value or None


def write_in(seat: str, kind: str, items: list[dict[str, Any]], instructions: str,
             extra: dict[str, Any] | None = None, out: Path | None = None) -> Path:
    """Write `<kind>.in.json` for a seat. `kind` is the step name, e.g. "score"."""
    envelope: dict[str, Any] = {"kind": f"{kind}.in", "version": VERSION, "created": _now(),
                                "seat": seat, "instructions": instructions}
    envelope.update(extra or {})
    envelope["items"] = items
    if out:
        path = Path(out)
    else:
        base, n = f"{stamp()}-{kind}", 1
        path = work_dir(seat) / f"{base}.in.json"
        while path.exists():          # two prepares within one second must not share a file
            n += 1
            path = work_dir(seat) / f"{base}-{n}.in.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def set_instructions(path: Path, instructions: str) -> None:
    """Update the `instructions` text of an in-file (needed once its out path is known)."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["instructions"] = instructions
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def read_out(path: Path, expect_kind: str) -> dict[str, Any]:
    """Read and check a seat's file. Raises ContractError on any contract violation."""
    path = Path(path)
    if not path.exists():
        raise ContractError(f"file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ContractError(f"{path.name} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ContractError(f"{path.name}: top level must be a JSON object")
    if data.get("kind") != expect_kind:
        raise ContractError(f"{path.name}: expected kind '{expect_kind}', got"
                            f" '{data.get('kind')}'")
    if data.get("version") != VERSION:
        raise ContractError(f"{path.name}: expected version {VERSION}, got"
                            f" {data.get('version')!r}")
    if not isinstance(data.get("items"), list):
        raise ContractError(f"{path.name}: 'items' must be a list")
    return data


def write_result(out_file: Path, kind: str, items: list[dict[str, Any]]) -> Path:
    """Write `<stamp>-<kind>.result.json` next to the seat's out file."""
    out_file = Path(out_file)
    name = out_file.name
    name = name.replace(".out.json", ".result.json") if ".out.json" in name \
        else out_file.stem + ".result.json"
    path = out_file.with_name(name)
    envelope = {"kind": f"{kind}.result", "version": VERSION, "created": _now(),
                "items": items}
    path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


@dataclass
class SubmitSummary:
    """What a `submit` command reports: the result file and one dict per item."""
    path: Path
    items: list[dict[str, Any]]

    @property
    def ok(self) -> bool:
        return all(bool(i.get("ok")) for i in self.items)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for item in self.items:
            key = str(item.get("status") or ("ok" if item.get("ok") else "failed"))
            out[key] = out.get(key, 0) + 1
        return out


def finish_submit(out_file: Path, kind: str, items: list[dict[str, Any]]) -> SubmitSummary:
    """Write the result file next to `out_file` and return the summary."""
    return SubmitSummary(write_result(out_file, kind, items), items)
