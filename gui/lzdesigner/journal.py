"""Deployment journal: an append-only record of what happened, for the as-built document.

Every step writes one JSON line to docs/deployments/<environment>/<stamp>/journal.jsonl:
the HLD import and the reviewer's decisions, the parameter file written, the
plan (what-if), each deployment status change, and the outputs. The as-built
document is rendered from it, so it records what was done, not what was meant.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEPLOYMENTS_DIR = "docs/deployments"


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


@dataclass
class Event:
    ts: str
    stage: str            # hld | design | plan | deploy | pipeline | document
    kind: str             # info | success | warning | error
    message: str
    data: dict[str, Any] = field(default_factory=dict)


class Journal:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = Path(directory) if directory else None
        self.events: list[Event] = []
        if self.directory and (self.directory / "journal.jsonl").exists():
            self.events = load(self.directory / "journal.jsonl")

    @classmethod
    def for_environment(cls, repo_root: Path, environment: str, run: str | None = None) -> "Journal":
        return cls(Path(repo_root) / DEPLOYMENTS_DIR / (environment or "production") / (run or stamp()))

    @property
    def path(self) -> Path | None:
        return self.directory / "journal.jsonl" if self.directory else None

    def record(self, stage: str, message: str, kind: str = "info", **data: Any) -> Event:
        ev = Event(now(), stage, kind, message, json.loads(json.dumps(data, default=str)))
        self.events.append(ev)
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev.__dict__, ensure_ascii=False) + "\n")
        return ev

    def last(self, stage: str, kind: str | None = None) -> Event | None:
        return next((e for e in reversed(self.events) if e.stage == stage and (kind is None or e.kind == kind)), None)


def load(path: Path) -> list[Event]:
    events = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            events.append(Event(d.get("ts", ""), d.get("stage", ""), d.get("kind", "info"), d.get("message", ""),
                                d.get("data") or {}))
    return events
