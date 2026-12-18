"""The tower: watches the activity log, asks Snap when a full review is worth
running, sends Savant the whole picture in one request, verifies what comes
back, and (in active mode) messages agents or blocks their commits."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

from .bundle import Bundle, render_diffs, render_issues, render_log
from .config import scrub
from .events import AGENT_KINDS, EventLog
from .llm import APIError, ChatClient, SnapClient
from .repo import render_snapshot
from .review import INSTRUCTIONS, RESPONSE_FORMAT, TASK, parse_review
from .verify import Sources, verify_review

SNAP_QUESTION = {
    "coordination": {
        "type": "noul",
        "instructions": (
            "Several AI coding agents work in parallel on one codebase. Does the new activity "
            "below include a decision, change or plan about something other agents could also "
            "depend on or touch: a data format or unit, a field, column, option or function "
            "name, a signature, a default value, a shared helper, a file others edit, or a "
            "team rule? Answer yes if a coordination review could be needed."),
    }
}
SNAP_MAX_CHARS = 600_000


class Tower:
    def __init__(self, *, log: EventLog, run_dir: Path, savant: ChatClient,
                 snap: SnapClient | None, repo_files: dict[str, str], base_ref: str,
                 agents: list[str], diff_provider: Callable[[], dict[str, str]],
                 mode: str = "active", effort: str = "high", checkpoint_every: int = 6,
                 triage_threshold: float = 0.5, max_reviews: int = 16,
                 gate_timeout: float = 3600.0, cache_key: str | None = None,
                 mailbox_dir: Path | None = None):
        assert mode in ("active", "watch")
        # For agents in other processes (Claude Code): messages also go to
        # <mailbox_dir>/<agent>.jsonl and hooks ask for reviews through files.
        self.mailbox_dir = Path(mailbox_dir) if mailbox_dir else None
        self.requests_dir = self.mailbox_dir / "gate_requests" if mailbox_dir else None
        if self.requests_dir:
            self.requests_dir.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.run_dir = Path(run_dir)
        self.savant = savant
        self.snap = snap
        self.repo_files = repo_files
        self.repo_text = render_snapshot(repo_files)
        self.base_ref = base_ref
        self.agents = list(agents)
        self.diff_provider = diff_provider
        self.mode = mode
        self.effort = effort
        self.checkpoint_every = checkpoint_every
        self.triage_threshold = triage_threshold
        self.max_reviews = max_reviews
        self.gate_timeout = gate_timeout
        self.cache_key = cache_key
        self.use_schema = True

        self.issues: dict[str, dict] = {}
        self.mailboxes: dict[str, list[str]] = {a: [] for a in self.agents}
        self.reviews: list[dict] = []
        self.reviewed_seq = 0
        # newest agent event (tower events never need reviewing)
        self.last_agent_seq = max((e["seq"] for e in log.snapshot() if e.get("agent") != "tower"), default=0)
        self.counters = {a: 0 for a in self.agents}
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.review_lock = threading.Lock()
        self.trigger = threading.Event()
        self.force = False
        self.reason = ""
        self.stopping = False
        self.thread = threading.Thread(target=self._loop, name="tower", daemon=True)
        (self.run_dir / "reviews").mkdir(parents=True, exist_ok=True)
        log.subscribe(self._on_event)

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.stopping = True
        self.trigger.set()
        self.thread.join(timeout=timeout)

    # -- triggers --------------------------------------------------------
    def _on_event(self, ev: dict) -> None:
        if ev.get("agent") == "tower" or ev.get("kind") not in AGENT_KINDS:
            return
        agent = ev["agent"]
        with self.lock:
            self.last_agent_seq = max(self.last_agent_seq, ev["seq"])
            if ev["kind"] == "tool_call":
                self.counters[agent] = self.counters.get(agent, 0) + 1
            fire = (ev["kind"] in ("message", "finish")
                    or self.counters.get(agent, 0) >= self.checkpoint_every)
            if fire:
                self.counters[agent] = 0
                self.reason = f"checkpoint ({agent}: {ev['kind']})"
                self.trigger.set()

    def _file_requests(self) -> bool:
        """Commit-gate requests written by hooks in other processes."""
        if not self.requests_dir:
            return False
        found = False
        for p in self.requests_dir.glob("*.json"):
            found = True
            p.unlink(missing_ok=True)
        if found:
            with self.lock:
                self.force = True
                self.reason = "commit gate (hook)"
        return found

    def _loop(self) -> None:
        while not self.stopping:
            self.save_state()
            if self._file_requests():
                self.trigger.set()
            if not self.trigger.wait(timeout=2.0):
                continue
            self.trigger.clear()
            if self.stopping:
                break
            with self.lock:
                forced, reason = self.force, self.reason or "checkpoint"
                self.force = False
            new = [e for e in self.log.since(self.reviewed_seq)
                   if e.get("agent") != "tower" and e.get("kind") in AGENT_KINDS]
            if not new:
                if forced:  # nothing new from agents: everything is already reviewed
                    with self.cv:
                        self.reviewed_seq = max(self.reviewed_seq, self.log.last_seq)
                        self.cv.notify_all()
                continue
            if not forced and self.snap is not None:
                p = self._triage(new)
                if p is not None and p < self.triage_threshold:
                    continue
            self.review(reason=reason)

    def _triage(self, new: list[dict]) -> float | None:
        state = "\n\n".join(t for t in (render_log(new),) if t)
        issues = render_issues(list(self.issues.values()))
        text = f"Agents: {', '.join(self.agents)}\nOpen issues:\n{issues}\n\nNew activity:\n{state}"
        try:
            answers = self.snap.decide(text[-SNAP_MAX_CHARS:], SNAP_QUESTION, label="triage")
            p = float(answers["coordination"]["noul"])
        except Exception as exc:  # Snap is an optimization; never block on it
            self.log.append("tower", "note", text=f"Snap triage failed ({exc!r}); reviewing anyway")
            return None
        self.log.append("tower", "triage", p=round(p, 4), events=len(new),
                        decision="review" if p >= self.triage_threshold else "skip")
        return p

    # -- the review ------------------------------------------------------
    def review(self, reason: str) -> dict | None:
        with self.review_lock:
            if len(self.reviews) >= self.max_reviews:
                self.log.append("tower", "note", text="review budget for this run used up")
                return None
            upto = self.log.last_seq
            events = [e for e in self.log.snapshot() if e["seq"] <= upto]
            diffs = self.diff_provider()
            with self.lock:
                issues = [dict(i, gate_passed=sorted(i["gate_passed"])) for i in self.issues.values()]
            bundle = Bundle(instructions=INSTRUCTIONS, repo=self.repo_text, log=render_log(events),
                            diffs=render_diffs(diffs), issues=render_issues(issues),
                            task=TASK.format(agents=", ".join(self.agents)), base=self.base_ref)
            stats = bundle.stats()
            n = len(self.reviews) + 1
            self.log.append("tower", "review_started", n=n, reason=reason, upto=upto, tokens=stats)
            t0 = time.time()
            try:
                res = self._call(bundle, n)
                parsed = parse_review(res.content)
            except Exception as exc:
                self.log.append("tower", "note", text=f"review {n} failed: {exc!r}"[:600])
                self.reviews.append({"n": n, "failed": True, "reason": reason})
                with self.cv:
                    self.cv.notify_all()
                return None
            src = Sources.build(events, diffs, self.repo_files)
            verified, rejected = verify_review(parsed, src)
            new_issues, resolved = self._update_issues(verified, parsed.get("resolved_keys", []), n)
            if self.mode == "active":
                for issue in new_issues:
                    for msg in issue["messages"]:
                        if msg.get("to") in self.mailboxes:
                            self._deliver(msg["to"], issue, msg.get("text", ""))
            record = {
                "n": n, "reason": reason, "upto_seq": upto, "started_wall": t0,
                "latency_s": round(time.time() - t0, 1), "tokens_est": stats,
                "usage": {"prompt": res.prompt_tokens, "cached": res.cached_tokens,
                          "completion": res.completion_tokens},
                "raw": res.content, "reasoning_chars": len(res.reasoning),
                "verified": verified, "rejected": rejected,
                "new_issue_keys": [i["key"] for i in new_issues], "resolved_keys": resolved,
                "notes": parsed.get("notes", ""),
            }
            (self.run_dir / "reviews" / f"review_{n:02d}.json").write_text(
                json.dumps(scrub(record), indent=2, ensure_ascii=False), encoding="utf-8")
            with self.cv:
                self.reviews.append(record)
                self.reviewed_seq = max(self.reviewed_seq, upto)
                self.cv.notify_all()
            self.log.append("tower", "review_done", n=n, latency_s=record["latency_s"],
                            prompt_tokens=res.prompt_tokens, cached_tokens=res.cached_tokens,
                            completion_tokens=res.completion_tokens,
                            verified=len(verified), rejected=len(rejected),
                            new_issues=record["new_issue_keys"], resolved=resolved)
            self._save_issues()
            return record

    def _call(self, bundle: Bundle, n: int):
        kwargs = dict(effort=self.effort, cache_key=self.cache_key, label=f"review-{n}",
                      max_tokens=64_000, meta={"review": n})
        if self.use_schema:
            try:
                return self.savant.complete(bundle.messages(), response_format=RESPONSE_FORMAT, **kwargs)
            except APIError as exc:
                if exc.status != 400:
                    raise
                self.use_schema = False  # fall back to JSON described in the prompt
        return self.savant.complete(bundle.messages(), **kwargs)

    def _update_issues(self, verified: list[dict], resolved_keys: list[str], n: int):
        new_issues, resolved = [], []
        now = round(time.time() - self.log.t0, 2)
        with self.lock:
            for c in verified:
                key = c["key"]
                old = self.issues.get(key)
                if old and old["status"] == "open":
                    old["last_review"] = n
                    old["evidence"] = c["evidence"]
                    continue
                issue = {
                    "key": key, "kind": c["kind"], "title": c["title"],
                    "severity": c.get("severity", "medium"), "agents": c["agents"],
                    "evidence": c["evidence"], "resolution": c.get("resolution", ""),
                    "why_tests_miss_it": c.get("why_tests_miss_it", ""),
                    "messages": c.get("messages", []), "status": "open",
                    "first_review": n, "last_review": n, "opened_t": now,
                    "reopened": bool(old), "gate_passed": set(),
                }
                self.issues[key] = issue
                new_issues.append(issue)
                self.log.append("tower", "issue", key=key, title=c["title"], issue_kind=c["kind"],
                                agents=c["agents"], severity=issue["severity"],
                                evidence=[{"ref": e.get("located_ref") or e.get("ref"),
                                           "quote": e.get("quote"), "agent": e.get("source_agent")}
                                          for e in c["evidence"] if e.get("verified")],
                                resolution=issue["resolution"], review=n)
            for key in resolved_keys:
                issue = self.issues.get(key)
                if issue and issue["status"] == "open":
                    issue["status"] = "resolved"
                    issue["resolved_review"] = n
                    issue["resolved_t"] = now
                    resolved.append(key)
                    self.log.append("tower", "issue_resolved", key=key, review=n)
        return new_issues, resolved

    def _deliver(self, agent: str, issue: dict, text: str) -> None:
        with self.lock:
            self.mailboxes[agent].append(f"[{issue['key']}] {text}")
        if self.mailbox_dir:
            with (self.mailbox_dir / f"{agent}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"key": issue["key"], "text": text, "ts": time.time()}) + "\n")
        self.log.append("tower", "intervention", to=agent, key=issue["key"], text=text)

    def save_state(self) -> None:
        """Small state file that out-of-process hooks poll."""
        with self.lock:
            state = {"reviewed_seq": self.reviewed_seq, "last_seq": self.last_agent_seq,
                     "reviews": len(self.reviews), "max_reviews": self.max_reviews,
                     "reviewing": self.review_lock.locked(), "ts": time.time(), "mode": self.mode}
        tmp = self.run_dir / "tower_state.json.tmp"
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(self.run_dir / "tower_state.json")

    def _save_issues(self) -> None:
        with self.lock:
            data = [dict(i, gate_passed=sorted(i["gate_passed"])) for i in self.issues.values()]
        (self.run_dir / "issues.json").write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                                  encoding="utf-8")

    # -- agent-facing ----------------------------------------------------
    def drain(self, agent: str) -> list[str]:
        with self.lock:
            msgs, self.mailboxes[agent] = self.mailboxes.get(agent, []), []
        return msgs

    def gate(self, agent: str) -> tuple[bool, str]:
        """Called before an agent commits. Waits until everything up to now has
        been reviewed, then blocks the commit (once per issue) if the agent is
        part of an open issue."""
        if self.mode != "active":
            return True, ""
        target = self.last_agent_seq
        deadline = time.time() + self.gate_timeout
        if len(self.reviews) >= self.max_reviews:
            deadline = time.time()  # no reviews left to wait for
        with self.cv:
            if self.reviewed_seq < target and time.time() < deadline:
                self.force = True
                self.reason = f"commit gate ({agent})"
                self.trigger.set()
            while self.reviewed_seq < target and time.time() < deadline and not self.stopping:
                self.cv.wait(timeout=5.0)
                if self.reviewed_seq < target and not self.trigger.is_set() and not self.review_lock.locked():
                    self.force = True
                    self.trigger.set()
            blocking = [i for i in self.issues.values()
                        if i["status"] == "open" and agent in i["agents"]
                        and agent not in i["gate_passed"]]
            for i in blocking:
                i["gate_passed"].add(agent)
        if not blocking:
            return True, ""
        lines = []
        for i in blocking:
            mine = [m["text"] for m in i["messages"] if m.get("to") == agent]
            lines.append(f"- [{i['key']}] {i['title']}: {mine[0] if mine else i['resolution']}")
        self._save_issues()
        return False, "Open coordination issues involve your work:\n" + "\n".join(lines)

    def summary(self) -> dict:
        with self.lock:
            return {"reviews": len(self.reviews),
                    "issues": [dict(i, gate_passed=sorted(i["gate_passed"])) for i in self.issues.values()]}
