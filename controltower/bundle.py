"""Builds the single request the tower sends to Savant.

Order matters for prompt caching: the instructions and the repository snapshot
never change during a run, and the activity log only grows at the end, so each
review re-reads most of its input from cache. Diffs and open issues change
every time, so they come last."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .events import fmt_clock, is_agent_event
from .repo import render_diff

# Characters per token by section, measured with Savant's own counts on the
# sqlite-utils runs (bench/density.py): line-numbered code ~3.4, the activity
# log ~1.9 (JSON tool calls and results), diffs ~2.3, prose ~3.5. Used only for
# display estimates; rate limiting uses the conservative llm.estimate_tokens.
SECTION_CPT = {"repo": 3.4, "log": 1.9, "diffs": 2.3, "issues": 3.0, "task": 3.5, "instructions": 3.5}

MAX_OUTPUT_CHARS = 20_000
MAX_REASONING_CHARS = 6_000


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[... {len(text) - limit} characters omitted ...]\n{text[-half:]}"


def _args(ev: dict) -> str:
    args = ev.get("args") or {}
    if isinstance(args, str):
        return args
    simple = {k: v for k, v in args.items() if not (isinstance(v, str) and "\n" in v)}
    blocks = {k: v for k, v in args.items() if isinstance(v, str) and "\n" in v}
    out = json.dumps(simple, ensure_ascii=False) if simple else ""
    for k, v in blocks.items():
        out += f"\n  <{k}>\n{v}\n  </{k}>"
    return out


def render_event(ev: dict, elide_reads: bool = True) -> str | None:
    """One event as text, prefixed with the id the tower cites (E<seq>)."""
    kind, agent = ev.get("kind"), ev.get("agent")
    head = f"[E{ev['seq']} {fmt_clock(ev.get('t', 0))} {agent}"
    if kind == "task":
        return f"{head} · TICKET]\n{ev.get('text', '')}"
    if kind == "message":
        sender = ev.get("sender", "team")
        return f"{head} · MESSAGE from {sender}]\n{ev.get('text', '')}"
    if kind == "assistant":
        parts = [f"{head} · SAYS]"]
        if ev.get("text"):
            parts.append(ev["text"])
        if ev.get("reasoning"):
            parts.append("(thinking) " + _clip(ev["reasoning"], MAX_REASONING_CHARS))
        return "\n".join(parts) if len(parts) > 1 else None
    if kind == "tool_call":
        return f"{head} → {ev.get('name')}] {_args(ev)}".rstrip()
    if kind == "tool_result":
        reads = ev.get("reads") or []
        if elide_reads and reads and all(r.get("same_as_base") for r in reads):
            spans = ", ".join(f"repo:{r['path']}:{r['start']}-{r['end']}" for r in reads)
            return (f"{head} ← {ev.get('name')}] read {spans} "
                    "(identical to the repository snapshot; elided)")
        status = "ok" if ev.get("ok", True) else "FAILED"
        return f"{head} ← {ev.get('name')}] {status}\n{_clip(ev.get('output', ''), MAX_OUTPUT_CHARS)}"
    if kind == "commit":
        files = ", ".join(ev.get("files") or [])
        return f"{head} · COMMIT {str(ev.get('sha', ''))[:8]}] {ev.get('message', '')}\n  files: {files}"
    if kind == "commit_blocked":
        return f"{head} · COMMIT BLOCKED] {ev.get('reason', '')}"
    if kind == "finish":
        return f"{head} · FINISHED] {ev.get('summary', '')}"
    if kind == "error":
        return f"{head} · ERROR] {ev.get('text', '')}"
    return None


def render_log(events: list[dict], agents: set[str] | None = None,
               elide_reads: bool = True) -> str:
    out = []
    for ev in events:
        if not is_agent_event(ev):
            continue
        if agents is not None and ev.get("agent") not in agents:
            continue
        text = render_event(ev, elide_reads=elide_reads)
        if text:
            out.append(text)
    return "\n\n".join(out)


def render_diffs(diffs: dict[str, str]) -> str:
    parts = [render_diff(agent, d) for agent, d in sorted(diffs.items()) if d.strip()]
    return "\n\n".join(p for p in parts if p) or "(no changes yet)"


def render_issues(issues: list[dict]) -> str:
    if not issues:
        return "(none yet)"
    rows = []
    for i in issues:
        rows.append(f"- [{i['status'].upper()}] key={i['key']} agents={','.join(i['agents'])}: "
                    f"{i['title']} (raised at review {i.get('first_review', '?')}; "
                    f"resolution asked: {i.get('resolution', '')})")
    return "\n".join(rows)


REPO_HEADER = ("# REPOSITORY SNAPSHOT\nThe repository every agent started from (base commit {base}). "
               "Lines are numbered; cite them as repo:<path>:<line>.\n\n")
LOG_HEADER = ("# TEAM ACTIVITY LOG\nEvery agent's tickets, messages, thinking, tool calls and "
              "results, interleaved in time order. Cite entries as E<number>. File reads that "
              "returned unmodified repository content are elided (the content is in the "
              "snapshot above).\n\n")
DIFF_HEADER = ("# CURRENT DIFFS\nEach agent's changes against the base commit, committed or not. "
               "Numbers are new-file line numbers; cite them as <agent>:<path>:<line>.\n\n")
ISSUES_HEADER = "# ISSUES ALREADY RAISED\n"


@dataclass
class Bundle:
    instructions: str
    repo: str
    log: str
    diffs: str
    issues: str
    task: str
    base: str = ""
    meta: dict = field(default_factory=dict)

    def sections(self) -> list[tuple[str, str]]:
        return [("repo", REPO_HEADER.format(base=self.base[:12]) + self.repo),
                ("log", LOG_HEADER + (self.log or "(no activity yet)")),
                ("diffs", DIFF_HEADER + self.diffs),
                ("issues", ISSUES_HEADER + self.issues),
                ("task", "# YOUR TASK\n" + self.task)]

    def messages(self) -> list[dict]:
        parts = [{"type": "text", "text": text} for _, text in self.sections() if text]
        return [{"role": "system", "content": self.instructions},
                {"role": "user", "content": parts}]

    def full_text(self) -> str:
        return "\n\n".join(text for _, text in self.sections())

    def stats(self) -> dict:
        """Per-section token estimates for display, until Savant's own count
        for the request arrives (the dashboard then switches to that)."""
        s = {name: int(len(text) / SECTION_CPT.get(name, 2.4)) + 1 for name, text in self.sections()}
        s["instructions"] = int(len(self.instructions) / SECTION_CPT["instructions"]) + 1
        s["total"] = sum(s.values())
        return s
