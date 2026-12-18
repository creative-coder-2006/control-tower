"""Deterministic evidence checker. Nothing the model says reaches an agent
unless every quote it relies on is found, verbatim, in the source it cites
(or, if the ref is slightly off, somewhere in the same kind of source)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .bundle import render_event
from .events import is_agent_event
from .repo import parse_diff

LINE_PREFIX = re.compile(r"^\s*(?:\d+\s*[+ ]?\||-\s*\||\s+-\|)\s?", re.M)
MIN_QUOTE = 6


def norm(text: str) -> str:
    text = text.replace("\r\n", "\n")
    text = LINE_PREFIX.sub("", text)
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip().lower()


def fragments(quote: str) -> list[str]:
    """Split a quote on ellipses the model used to skip text."""
    q = norm(quote).strip(" '\"`")
    parts = [p.strip(" '\"`") for p in re.split(r"\.\.\.|…|\[\.\.\.\]", q)]
    return [p for p in parts if len(p) >= MIN_QUOTE]


def contains(haystack_norm: str, quote: str) -> bool:
    frags = fragments(quote)
    if not frags:
        return False
    pos = 0
    for f in frags:
        i = haystack_norm.find(f, pos)
        if i < 0:
            return False
        pos = i + len(f)
    return True


@dataclass
class Sources:
    events: dict[int, tuple[str, str]]          # seq -> (agent, normalized text)
    diffs: dict[str, dict[str, list[str]]]      # agent -> path -> lines (index = new line no)
    diff_text: dict[str, dict[str, str]]        # agent -> path -> normalized whole file diff
    repo: dict[str, list[str]]                  # path -> lines (index 0 = line 1)
    repo_norm: dict[str, str]
    agents: set[str]

    @classmethod
    def build(cls, events: list[dict], diffs: dict[str, str], repo_files: dict[str, str]) -> "Sources":
        ev_idx = {}
        for ev in events:
            if not is_agent_event(ev):
                continue
            shown = render_event(ev, elide_reads=True) or ""
            full = render_event(ev, elide_reads=False) or ""
            ev_idx[ev["seq"]] = (ev["agent"], norm(shown + "\n" + full))
        d_lines: dict[str, dict[str, list[str]]] = {}
        d_text: dict[str, dict[str, str]] = {}
        for agent, diff in diffs.items():
            for fd in parse_diff(diff):
                numbered: dict[int, str] = {}
                for sign, no, text in fd.lines:
                    if no is not None:
                        numbered[no] = text
                size = max(numbered) if numbered else 0
                lines = [""] * (size + 1)
                for no, text in numbered.items():
                    lines[no] = text
                d_lines.setdefault(agent, {})[fd.path] = lines
                d_text.setdefault(agent, {})[fd.path] = norm("\n".join(t for _, _, t in fd.lines))
        repo_lines = {p: t.split("\n") for p, t in repo_files.items()}
        agents = {a for a, _ in ev_idx.values()} | set(diffs)
        return cls(ev_idx, d_lines, d_text, repo_lines,
                   {p: norm(t) for p, t in repo_files.items()}, agents)


REF_EVENT = re.compile(r"^\s*\[?E(\d+)\b")
REF_LOC = re.compile(r"^\s*([A-Za-z0-9_.-]+):(.+?):(\d+)(?:\s*-\s*(\d+))?\s*$")
REF_FILE = re.compile(r"^\s*([A-Za-z0-9_.-]+):(.+?)\s*$")


def _window(lines: list[str], start: int, end: int, pad: int = 6) -> str:
    lo, hi = max(1, start - pad), min(len(lines) - 1, end + pad)
    return norm("\n".join(lines[lo:hi + 1])) if hi >= lo else ""


def check_evidence(item: dict, src: Sources) -> dict:
    """Returns the item with verified, source_agent, located_ref, note."""
    ref, quote = str(item.get("ref", "")).strip(), str(item.get("quote", ""))
    out = dict(item, verified=False, source_agent=None, located_ref=None, note="")
    if not fragments(quote):
        out["note"] = "quote too short to verify"
        return out

    m = REF_EVENT.match(ref)
    if m:
        seq = int(m.group(1))
        if seq in src.events and contains(src.events[seq][1], quote):
            return dict(out, verified=True, source_agent=src.events[seq][0], located_ref=f"E{seq}")
        for s, (agent, text) in sorted(src.events.items(), key=lambda kv: abs(kv[0] - seq)):
            if contains(text, quote):
                return dict(out, verified=True, source_agent=agent, located_ref=f"E{s}",
                            note=f"quote found at E{s}, not E{seq}")
        out["note"] = "quote not found in the activity log"
        return out

    m = REF_LOC.match(ref) or REF_FILE.match(ref)
    if m:
        owner, path = m.group(1), m.group(2).strip()
        start = int(m.group(3)) if m.re is REF_LOC else None
        end = int(m.group(4) or start) if m.re is REF_LOC else None
        if owner == "repo":
            lines = src.repo.get(path)
            if lines is not None:
                if start and contains(_window([""] + lines, start, end), quote):
                    return dict(out, verified=True, source_agent="repo", located_ref=ref)
                if contains(src.repo_norm.get(path, ""), quote):
                    return dict(out, verified=True, source_agent="repo", located_ref=f"repo:{path}",
                                note="quote is in the file but not at the cited line")
            for p, text in src.repo_norm.items():
                if contains(text, quote):
                    return dict(out, verified=True, source_agent="repo", located_ref=f"repo:{p}",
                                note=f"quote found in repo:{p}")
            out["note"] = "quote not found in the repository snapshot"
            return out
        if owner in src.diffs:
            lines = src.diffs[owner].get(path)
            if lines is not None:
                if start and contains(_window(lines, start, end), quote):
                    return dict(out, verified=True, source_agent=owner, located_ref=ref)
                if contains(src.diff_text[owner].get(path, ""), quote):
                    return dict(out, verified=True, source_agent=owner, located_ref=f"{owner}:{path}",
                                note="quote is in the diff but not at the cited line")
            for p, text in src.diff_text[owner].items():
                if contains(text, quote):
                    return dict(out, verified=True, source_agent=owner, located_ref=f"{owner}:{p}",
                                note=f"quote found in {owner}:{p}")
            # the agent may have said it in the log instead of the diff
            for s, (agent, text) in src.events.items():
                if agent == owner and contains(text, quote):
                    return dict(out, verified=True, source_agent=agent, located_ref=f"E{s}",
                                note=f"quote found at E{s}")
            out["note"] = f"quote not found in {owner}'s diff"
            return out

    # unknown ref format: search everything, attribute to the real source
    for s, (agent, text) in src.events.items():
        if contains(text, quote):
            return dict(out, verified=True, source_agent=agent, located_ref=f"E{s}",
                        note="ref unreadable; quote found in the log")
    for agent, files in src.diff_text.items():
        for p, text in files.items():
            if contains(text, quote):
                return dict(out, verified=True, source_agent=agent, located_ref=f"{agent}:{p}",
                            note="ref unreadable; quote found in a diff")
    out["note"] = "ref unreadable and quote not found"
    return out


CROSS_AGENT = {"format_mismatch", "contract_mismatch", "divergent_semantics",
               "duplicate_work", "assumption_conflict", "other"}


def verify_conflict(conflict: dict, src: Sources) -> dict:
    checked = [check_evidence(e, src) for e in conflict.get("evidence", [])]
    good = [e for e in checked if e["verified"]]
    agents = sorted({e["source_agent"] for e in good if e["source_agent"] in src.agents})
    out = dict(conflict, evidence=checked, evidence_agents=agents,
               quotes_checked=len(checked), quotes_verified=len(good))
    if len(good) < 2:
        return dict(out, verified=False, reject_reason=f"only {len(good)} of {len(checked)} quotes verified")
    if conflict.get("kind") == "rule_violation":
        if not agents:
            return dict(out, verified=False, reject_reason="no verified evidence from an agent")
    elif len(agents) < 2:
        return dict(out, verified=False,
                    reject_reason="verified evidence comes from only one agent")
    claimed = {a for a in conflict.get("agents", []) if a in src.agents}
    out["agents"] = sorted(claimed | set(agents)) if claimed else agents
    return dict(out, verified=True, reject_reason="")


def verify_review(parsed: dict, src: Sources) -> tuple[list[dict], list[dict]]:
    verified, rejected = [], []
    for c in parsed.get("conflicts", []):
        v = verify_conflict(c, src)
        (verified if v["verified"] else rejected).append(v)
    return verified, rejected
