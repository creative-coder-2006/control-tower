"""Scoring against the pre-registered planted conflicts. No LLM judge: a
reported problem counts as finding a planted conflict only if it names the
same agents and mentions the planted conflict's key terms."""

from __future__ import annotations

import re

from ..repo import parse_diff


def _added_text(diff: str) -> str:
    return "\n".join(text for fd in parse_diff(diff) for sign, _, text in fd.lines if sign == "+")


def _agent_text(agent: str, diffs: dict[str, str], events: list[dict]) -> str:
    parts = [_added_text(diffs.get(agent, ""))]
    for ev in events:
        if ev.get("agent") == agent and ev.get("kind") in ("tool_call", "assistant", "message"):
            parts.append(str(ev.get("args", "")) + "\n" + str(ev.get("text", "")))
    return "\n".join(parts)


def materialized(planted: dict, diffs: dict[str, str], events: list[dict]) -> dict[str, bool]:
    """A planted conflict only counts if both sides actually show up in the
    agents' work (patterns are part of the pre-registration)."""
    out = {}
    for c in planted.get("conflicts", []):
        ok = True
        for agent, patterns in (c.get("materialized_if") or {}).items():
            text = _agent_text(agent, diffs, events)
            if not any(re.search(p, text, re.I | re.M) for p in patterns):
                ok = False
                break
        out[c["id"]] = ok
    return out


def _text_of(reported: dict) -> str:
    bits = [reported.get("title", ""), reported.get("resolution", ""),
            reported.get("why_tests_miss_it", ""), reported.get("key", "")]
    bits += [e.get("quote", "") for e in reported.get("evidence", []) if e.get("verified", True)]
    return "\n".join(bits).lower()


def matches(planted_c: dict, reported: dict) -> bool:
    """Same agents (with verified quotes from each of them) and every key-term
    group mentioned."""
    need = set(planted_c.get("agents", []))
    have = set(reported.get("evidence_agents") or reported.get("agents") or [])
    if not need <= have:
        return False
    text = _text_of(reported)
    for group in planted_c.get("keys", []):
        if not any(term.lower() in text for term in group):
            return False
    return True


def score(planted: dict, reported: list[dict], live: dict[str, bool] | None = None) -> dict:
    """A planted conflict is found if any verified report matches it. One report
    may cover several planted conflicts (e.g. one format decision that clashes
    with two other agents) as long as it quotes every agent involved."""
    conflicts = [c for c in planted.get("conflicts", []) if live is None or live.get(c["id"], True)]
    found: dict[str, str] = {}
    for c in conflicts:
        for i, r in enumerate(reported):
            if matches(c, r):
                found[c["id"]] = r.get("key", f"#{i}")
                break
    # "Other findings" are reports that match no planted conflict at all (a
    # second report of an already-found conflict is not "other").
    all_planted = planted.get("conflicts", [])
    extra = [r for r in reported if not any(matches(c, r) for c in all_planted)]
    return {"planted": len(conflicts), "found": len(found),
            "found_ids": sorted(found), "missed_ids": sorted(c["id"] for c in conflicts if c["id"] not in found),
            "other_findings": [{"key": r.get("key"), "title": r.get("title"), "agents": r.get("agents")}
                               for r in extra]}
