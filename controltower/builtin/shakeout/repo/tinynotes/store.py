"""A tiny JSON-backed notes store."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    """Current time as an ISO-8601 UTC string, e.g. 2026-12-16T09:30:00Z.

    Every timestamp in tinynotes uses this format (see docs/CONVENTIONS.md)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Note:
    id: int
    title: str
    body: str = ""
    created_at: str = field(default_factory=utc_now_iso)


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.notes: list[Note] = []
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.notes = [Note(**n) for n in data.get("notes", [])]

    def save(self) -> None:
        payload = {"notes": [asdict(n) for n in self.notes]}
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def add_note(self, title: str, body: str = "") -> Note:
        note = Note(id=max((n.id for n in self.notes), default=0) + 1, title=title, body=body)
        self.notes.append(note)
        self.save()
        return note

    def get(self, note_id: int) -> Note:
        for note in self.notes:
            if note.id == note_id:
                return note
        raise KeyError(note_id)

    def list_notes(self) -> list[Note]:
        return list(self.notes)
