"""The team activity log: one append-only, chronological JSONL stream for every
agent (and the tower). Every event gets a sequence number, which is how the
tower cites it (E<seq>)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

from .config import scrub

# Event kinds written by agents and adapters.
AGENT_KINDS = {"task", "message", "assistant", "tool_call", "tool_result",
               "commit", "commit_blocked", "finish", "error"}
# Event kinds written by the tower (kept out of the bundle, except interventions
# which also appear as "message" events in the target agent's stream).
TOWER_KINDS = {"triage", "review_started", "review_done", "issue", "issue_resolved",
               "intervention", "outcome", "run_started", "run_finished", "note"}


class EventLog:
    def __init__(self, path: Path, t0: float | None = None):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.events: list[dict] = []
        self.listeners: list[Callable[[dict], None]] = []
        self.t0 = t0 if t0 is not None else time.time()
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.events.append(json.loads(line))
            if self.events and "wall" in self.events[0]:
                self.t0 = self.events[0]["wall"] - self.events[0]["t"]
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, agent: str, kind: str, **data) -> dict:
        with self.lock:
            now = time.time()
            ev = {"seq": len(self.events) + 1, "t": round(now - self.t0, 2),
                  "wall": round(now, 3), "agent": agent, "kind": kind, **scrub(data)}
            self.events.append(ev)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            listeners = list(self.listeners)
        for fn in listeners:
            try:
                fn(ev)
            except Exception as exc:  # a listener must never break an agent
                print(f"[events] listener error: {exc!r}")
        return ev

    def subscribe(self, fn: Callable[[dict], None]) -> None:
        with self.lock:
            self.listeners.append(fn)

    def since(self, seq: int) -> list[dict]:
        with self.lock:
            return [e for e in self.events if e["seq"] > seq]

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.events)

    @property
    def last_seq(self) -> int:
        with self.lock:
            return self.events[-1]["seq"] if self.events else 0


def load_events(path: Path) -> list[dict]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def is_agent_event(ev: dict) -> bool:
    return ev.get("agent") != "tower" and ev.get("kind") in AGENT_KINDS


def fmt_clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"
