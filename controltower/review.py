"""The tower's review: instructions, the output schema, and parsing."""

from __future__ import annotations

import json
import re

KINDS = ["format_mismatch", "contract_mismatch", "divergent_semantics", "duplicate_work",
         "rule_violation", "assumption_conflict", "other"]

INSTRUCTIONS = """You are Control Tower, the tech lead overseeing a team of AI coding agents that work in parallel on one repository. Each agent works alone in its own git branch and cannot see the others; their branches are merged when they finish.

You receive, in one request: the whole repository as it was when they started, the complete activity log of every agent (tickets, messages, thinking, tool calls and results, in time order), every agent's current diff, and the issues you have already raised.

Find COORDINATION PROBLEMS: places where two agents' work (or an agent's work and a team rule or established contract in the repository) does not fit together, so the merged code would be wrong, inconsistent or wasteful even though each branch looks fine and its own tests pass. Typical problems:
- format_mismatch: one side writes a value in one format or unit, another reads or compares it in another (timestamps, ids, units, encodings).
- contract_mismatch: producer and consumer disagree on names, fields, shapes, option names or return values.
- divergent_semantics: two implementations of the same idea that behave differently.
- duplicate_work: two agents building the same thing separately.
- rule_violation: work that breaks a team rule, decision record or convention documented in the repository or given to the team.
- assumption_conflict: an agent relies on behaviour another agent has changed or decided differently.

Rules:
1. Report only problems backed by evidence you can quote word for word from this request. Every evidence item needs a ref and an exact quote copied from that source (one line or a short span, no paraphrase). Refs: E<number> for an activity-log entry, <agent>:<path>:<line> for a diff line, repo:<path>:<line> for the repository snapshot.
2. A cross-agent problem needs evidence from at least two different agents. A rule violation needs the rule (repo or log) and the offending work.
3. Decisions an agent has announced but not implemented yet count: catching them early is the point.
4. Ignore style, single-agent bugs unrelated to coordination, and anything already marked RESOLVED unless it came back.
5. For every problem, choose one resolution and write a short, direct message to each agent that has to change something, telling them exactly what to do. Be concrete: exact field names, formats, function names, file paths, signatures and return types. A resolution must keep every requirement the agents were given in their tickets and in messages from the product manager or anyone else: every input format, option and behaviour they were asked for. Only where two requirements truly contradict, decide by a documented team rule, then the established repository convention, then whichever side more code already depends on, and tell the agent whose requirement loses why.
6. The agents cannot see each other's branches until the merge. Never tell an agent to call code that another agent will write: on its own branch that code does not exist, so it will write its own version to make its tests pass, and the two versions collide at the merge. When more than one agent's code needs the same helper, write the complete helper (up to about 60 lines) into your message to every one of those agents, identical character for character, and say exactly where it goes (file and spot, for example "at the end of sqlite_utils/utils.py"). Tell them to paste it verbatim, not to change or rename it, and not to keep any other version. Put every import the helper needs inside its function body, so the agents' module-level imports cannot clash. Name exactly one of those agents to write the helper's tests. The helper must do everything each of those agents was asked to do (rule 5): if their versions accept different inputs, it accepts all of them. If the shared logic would be longer than that, split the work so that only one agent's code calls it, and give that agent the whole job.
7. Give every problem a stable lowercase key (for example "updated-at-format"). Reuse the key of an issue already raised if it is the same problem. List keys of raised issues that are now fixed under resolved_keys.
8. If nothing is wrong, return an empty list. Do not invent problems.

Reply with JSON only, matching the schema."""

SCHEMA = {
    "type": "object",
    "properties": {
        "conflicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "kind": {"type": "string", "enum": KINDS},
                    "title": {"type": "string"},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "agents": {"type": "array", "items": {"type": "string"}},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"ref": {"type": "string"}, "quote": {"type": "string"}},
                            "required": ["ref", "quote"], "additionalProperties": False}},
                    "why_tests_miss_it": {"type": "string"},
                    "resolution": {"type": "string"},
                    "messages": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"to": {"type": "string"}, "text": {"type": "string"}},
                            "required": ["to", "text"], "additionalProperties": False}},
                },
                "required": ["key", "kind", "title", "severity", "agents", "evidence",
                             "why_tests_miss_it", "resolution", "messages"],
                "additionalProperties": False}},
        "resolved_keys": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["conflicts", "resolved_keys", "notes"],
    "additionalProperties": False,
}

TASK = ("Review the team's work so far and report coordination problems as JSON "
        "(fields: conflicts[key, kind, title, severity, agents, evidence[ref, quote], "
        "why_tests_miss_it, resolution, messages[to, text]], resolved_keys, notes). "
        "Agents on this team: {agents}.")

RESPONSE_FORMAT = {"type": "json_schema",
                   "json_schema": {"name": "tower_review", "strict": True, "schema": SCHEMA}}


def parse_review(text: str) -> dict:
    """Parse the model's JSON, tolerating code fences or stray prose."""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("no JSON object in review output")
        data = json.loads(text[start:end + 1])
    data.setdefault("conflicts", [])
    data.setdefault("resolved_keys", [])
    data.setdefault("notes", "")
    for c in data["conflicts"]:
        c.setdefault("key", re.sub(r"[^a-z0-9]+", "-", c.get("title", "issue").lower()).strip("-")[:48])
        c.setdefault("kind", "other")
        c.setdefault("severity", "medium")
        c.setdefault("agents", [])
        c.setdefault("evidence", [])
        c.setdefault("messages", [])
        c.setdefault("resolution", "")
        c.setdefault("why_tests_miss_it", "")
        c["agents"] = [str(a).strip() for a in c["agents"]]
    return data
