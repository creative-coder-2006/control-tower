"""The review conditions compared in the split test. Every condition gets the
same instructions, the same model and the same verifier; only how much of the
team's material it sees in one request changes."""

from __future__ import annotations

import json  # noqa: F401  (used by search_agent)
from dataclasses import dataclass, field
from pathlib import Path

from ..bundle import Bundle, render_diffs, render_log
from ..events import load_events
from ..repo import render_snapshot, snapshot
from ..review import INSTRUCTIONS, TASK
from ..scenario import load as load_scenario
from .bm25 import BM25
from .density import split_with_offsets

FRESH = "(none: this is a fresh review of the finished work)"
# The search agent's reading budget is counted in tokens using a measured
# density profile of the material (density.py): code and logs tokenize at very
# different rates, so a single average is not enough. Without a profile, budgets
# fall back to the run's average characters per token (measured from the
# whole-picture request, at 97%), and failing that to a conservative 2.0.
BUDGET_CPT = 2.0


@dataclass
class Recorded:
    run_dir: Path
    meta: dict
    events: list[dict]
    diffs: dict[str, str]
    repo_files: dict[str, str]
    agents: list[str]
    tickets: dict[str, str] = field(default_factory=dict)
    cpt: float = BUDGET_CPT  # characters per token used to size baseline budgets
    profile: object | None = None  # density.Profile for _full_text(), when measured

    def tokens(self, start: int, length: int) -> float:
        if self.profile is not None:
            return self.profile.tokens(start, length)
        return length / self.cpt


def message_chars(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            total += len(c)
        elif isinstance(c, list):
            total += sum(len(p.get("text", "")) for p in c if isinstance(p, dict))
    return total


def calibrate(rec: "Recorded", full_messages: list[dict], prompt_tokens: int) -> float:
    """Measured characters per token for this run's material (97% for safety)."""
    if prompt_tokens > 0:
        rec.cpt = round(0.97 * message_chars(full_messages) / prompt_tokens, 3)
    return rec.cpt


def load_recorded(run_dir: Path) -> Recorded:
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    events = load_events(run_dir / "events.jsonl")
    diffs = json.loads((run_dir / "final_diffs.json").read_text(encoding="utf-8"))
    sc = load_scenario(meta["scenario"])
    repo_files = snapshot(sc.repo_path, meta["base_ref"], skip_paths=tuple(meta.get("snapshot_skip", [])))
    tickets = {e["agent"]: e.get("text", "") for e in events if e.get("kind") == "task"}
    return Recorded(run_dir, meta, events, diffs, repo_files, meta["agents"], tickets)


@dataclass
class Req:
    label: str
    messages: list[dict]
    tokens: int


def _task(rec: Recorded, note: str = "") -> str:
    return TASK.format(agents=", ".join(rec.agents)) + (f"\n\n{note}" if note else "")


def full(rec: Recorded) -> list[Req]:
    b = Bundle(INSTRUCTIONS, render_snapshot(rec.repo_files), render_log(rec.events),
               render_diffs(rec.diffs), FRESH, _task(rec), base=rec.meta["base_ref"])
    return [Req("full", b.messages(), b.stats()["total"])]


def per_agent(rec: Recorded) -> list[Req]:
    out = []
    for a in rec.agents:
        note = (f"You are shown only Agent {a}'s activity and diff, plus the repository. "
                "The other agents' work is not available in this request.")
        b = Bundle(INSTRUCTIONS, render_snapshot(rec.repo_files), render_log(rec.events, agents={a}),
                   render_diffs({a: rec.diffs.get(a, "")}), FRESH, _task(rec, note),
                   base=rec.meta["base_ref"])
        out.append(Req(f"per_agent:{a}", b.messages(), b.stats()["total"]))
    return out


def _full_text(rec: Recorded) -> str:
    b = Bundle(INSTRUCTIONS, render_snapshot(rec.repo_files), render_log(rec.events),
               render_diffs(rec.diffs), FRESH, "", base=rec.meta["base_ref"])
    return "\n\n".join(text for name, text in b.sections() if name != "task")


SEARCH_TOOLS = [
    {"type": "function", "function": {
        "name": "search", "description": "BM25 search over the team's material. Returns chunk ids with a short preview.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer", "description": "results, default 8"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read", "description": "Read whole chunks by id. Counts against your reading budget.",
        "parameters": {"type": "object", "properties": {
            "ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["ids"]}}},
]


def search_agent(rec: Recorded, client, label: str, budget_tokens: int = 128_000,
                 max_rounds: int = 14, effort: str = "high"):
    """The strongest short-context baseline: an agent that can search the same
    material and read chunks, but holds at most `budget_tokens` of it."""
    from ..llm import ChatResult
    pieces = split_with_offsets(_full_text(rec), int(1_500 * rec.cpt))
    chunks = [c for _, c in pieces]
    cost = [rec.tokens(start, len(c)) for start, c in pieces]
    index = BM25(chunks)
    budget = budget_tokens - 8_000
    used, seen = 0.0, set()
    total_tokens = sum(cost)
    system = (INSTRUCTIONS + "\n\nYou cannot see the team's material directly. Use the search and read "
              f"tools: the material is {len(chunks)} chunks (about {int(total_tokens):,} tokens) covering the "
              "repository snapshot, every agent's activity log and every agent's diff. You can read at most "
              f"{budget_tokens // 1000}K tokens of it. Quote evidence exactly as it appears in the chunks. "
              "When you are done, stop calling tools and reply with the JSON report.")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": _task(rec)}]
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "prompt_tokens_details": {"cached_tokens": 0}}
    res, largest = None, 0
    for _ in range(max_rounds):
        res = client.complete(messages, tools=SEARCH_TOOLS, effort=effort, max_tokens=64_000,
                              label=label)
        largest = max(largest, res.prompt_tokens)
        usage["prompt_tokens"] += res.prompt_tokens
        usage["completion_tokens"] += res.completion_tokens
        usage["prompt_tokens_details"]["cached_tokens"] += res.cached_tokens
        if not res.tool_calls:
            break
        messages.append({"role": "assistant", "content": res.content or "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
            for c in res.tool_calls]})
        for c in res.tool_calls:
            try:
                args = json.loads(c["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            if c["name"] == "search":
                hits = index.top(str(args.get("query", "")), max(1, min(int(args.get("k") or 8), 20)))
                out = "\n".join(f"[{i}] {chunks[i][:220].replace(chr(10), ' ')}" for i in hits)
            elif c["name"] == "read":
                parts = []
                for i in args.get("ids") or []:
                    if not isinstance(i, int) or not 0 <= i < len(chunks):
                        continue
                    if i in seen:
                        parts.append(f"[{i}] (already read)")
                        continue
                    if used + cost[i] > budget:
                        parts.append(f"[{i}] (reading budget exhausted: write your report now)")
                        continue
                    seen.add(i)
                    used += cost[i]
                    parts.append(f"[{i}]\n{chunks[i]}")
                out = "\n\n".join(parts) or "(nothing read)"
            else:
                out = "unknown tool"
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": out})
    else:
        messages.append({"role": "user", "content": "Stop searching and reply with the JSON report now."})
        res = client.complete(messages, effort=effort, max_tokens=64_000, label=label)
        largest = max(largest, res.prompt_tokens)
        usage["prompt_tokens"] += res.prompt_tokens
        usage["completion_tokens"] += res.completion_tokens
    out = ChatResult(content=res.content if res else "", usage=usage, latency=0.0)
    out.read_chunks = len(seen)
    out.largest_call = largest  # the most context it ever held at once
    return out


CONDITIONS = {"full": full, "per_agent": per_agent}
AGENTIC = {"search_agent": search_agent}
