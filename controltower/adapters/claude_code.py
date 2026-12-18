"""Claude Code adapter.

- Tails each agent's Claude Code session transcript (JSONL) into the tower's
  activity log.
- A PreToolUse hook holds `git commit` until the tower has reviewed the latest
  activity, and blocks it (once per issue) if the agent is part of an open issue.
- A PostToolUse hook hands the tower's messages to the running session as
  additional context, so agents hear about a conflict while they work."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from ..config import ROOT
from ..events import EventLog

PROJECTS = Path(os.path.expanduser("~")) / ".claude" / "projects"
COMMIT = re.compile(r"\bgit\b[^|;&\n]*\bcommit\b")


def project_dir_for(cwd: Path) -> Path:
    """Claude Code keeps sessions under ~/.claude/projects/<cwd with every
    non-alphanumeric character replaced by '-'>."""
    return PROJECTS / re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve()))


def newest_session(cwd: Path, since: float = 0.0) -> Path | None:
    d = project_dir_for(cwd)
    if not d.exists():
        return None
    files = [p for p in d.glob("*.jsonl") if p.stat().st_mtime >= since]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


class SessionReader:
    """Incrementally converts one transcript into activity-log events."""

    def __init__(self, path: Path, agent: str):
        self.path = Path(path)
        self.agent = agent
        self.offset = 0
        self.buf = b""
        self.tool_names: dict[str, str] = {}
        self.got_task = False

    def poll(self) -> list[tuple[str, dict]]:
        try:
            with self.path.open("rb") as f:
                f.seek(self.offset)
                data = f.read()
                self.offset = f.tell()
        except OSError:
            return []
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        out = []
        for raw in lines:
            try:
                rec = json.loads(raw.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            out.extend(self.convert(rec))
        return out

    def convert(self, rec: dict) -> list[tuple[str, dict]]:
        kind, msg = rec.get("type"), rec.get("message")
        if kind not in ("user", "assistant") or not isinstance(msg, dict):
            return []
        content = msg.get("content")
        out: list[tuple[str, dict]] = []
        if kind == "user":
            if isinstance(content, str) or (isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "text" for b in content)):
                text = _text(content).strip()
                if text and not text.startswith("<"):  # skip harness-injected blocks
                    if not self.got_task:
                        self.got_task = True
                        out.append(("task", {"title": text.split("\n")[0][:120], "text": text}))
                    else:
                        out.append(("message", {"sender": "user", "text": text}))
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    tid = b.get("tool_use_id", "")
                    out.append(("tool_result", {"name": self.tool_names.get(tid, "tool"), "call_id": tid,
                                                "ok": not b.get("is_error", False),
                                                "output": _text(b.get("content"))[:20_000]}))
            return out
        texts, thinking = [], []
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                texts.append(b.get("text", ""))
            elif b.get("type") == "thinking":
                thinking.append(b.get("thinking", ""))
            elif b.get("type") == "tool_use":
                self.tool_names[b.get("id", "")] = b.get("name", "")
        if texts or thinking:
            out.append(("assistant", {"text": "\n".join(texts), "reasoning": "\n".join(thinking)}))
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                out.append(("tool_call", {"name": b.get("name", ""), "args": b.get("input") or {},
                                          "call_id": b.get("id", "")}))
        return out


class Watcher(threading.Thread):
    """Feeds every agent's Claude Code session into the log, and logs the
    tower messages that hooks have delivered."""

    def __init__(self, log: EventLog, worktrees: dict[str, Path], mailbox_dir: Path,
                 sessions: dict[str, Path] | None = None, started: float | None = None):
        super().__init__(name="claude-watcher", daemon=True)
        self.log = log
        self.worktrees = worktrees
        self.mailbox_dir = Path(mailbox_dir)
        self.started = started or time.time()
        self.readers: dict[str, SessionReader] = {
            a: SessionReader(p, a) for a, p in (sessions or {}).items()}
        self.delivered_offsets: dict[str, int] = {}
        self.stopping = False

    def run(self) -> None:
        while not self.stopping:
            for agent, wt in self.worktrees.items():
                if agent not in self.readers:
                    path = newest_session(wt, since=self.started - 5)
                    if path:
                        self.readers[agent] = SessionReader(path, agent)
                        self.log.append("tower", "note", text=f"watching Agent {agent}: {path.name}")
                reader = self.readers.get(agent)
                if reader:
                    for kind, data in reader.poll():
                        self.log.append(agent, kind, **data)
                self._delivered(agent)
            time.sleep(1.0)

    def _delivered(self, agent: str) -> None:
        p = self.mailbox_dir / f"{agent}.delivered.jsonl"
        if not p.exists():
            return
        with p.open("rb") as f:
            f.seek(self.delivered_offsets.get(agent, 0))
            data = f.read()
            self.delivered_offsets[agent] = f.tell()
        for line in data.decode("utf-8", "replace").splitlines():
            if line.strip():
                m = json.loads(line)
                self.log.append(agent, "message", sender="tech lead (Control Tower)", text=m.get("text", ""))


# -- hooks (run by Claude Code in the agent's process) ----------------------

def install_hooks(worktree: Path, run_dir: Path, agent: str, python: str | None = None,
                  gate_timeout: int = 900) -> Path:
    from ..config import launcher
    base = f"{launcher()} hook" if python is None else f'"{python}" "{ROOT / "ct.py"}" hook'
    args = f'--run "{run_dir}" --agent {agent}'
    settings = {"hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": f"{base} pre {args}", "timeout": gate_timeout + 30}]}],
        "PostToolUse": [{"matcher": "*", "hooks": [
            {"type": "command", "command": f"{base} post {args}", "timeout": 30}]}],
    }}
    target = Path(worktree) / ".claude" / "settings.local.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_json(target, {}) if target.exists() else {}
    if isinstance(existing, dict) and existing:
        # keep the repository's own local settings; replace only our hooks
        hooks = existing.setdefault("hooks", {})
        for event, entries in settings["hooks"].items():
            kept = [e for e in hooks.get(event, [])
                    if not any(" hook pre " in h.get("command", "") or " hook post " in h.get("command", "")
                               for h in e.get("hooks", []))]
            hooks[event] = kept + entries
        settings = existing
    target.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    return target


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def hook_pre(run_dir: Path, agent: str, stdin: str, timeout: float = 900) -> tuple[int, str]:
    """Returns (exit code, message for Claude). Exit 2 blocks the tool call."""
    try:
        data = json.loads(stdin or "{}")
    except json.JSONDecodeError:
        return 0, ""
    if data.get("tool_name") != "Bash":
        return 0, ""
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not COMMIT.search(cmd):
        return 0, ""
    run_dir = Path(run_dir)
    if _read_json(run_dir / "tower_state.json", {}).get("mode") == "watch":
        return 0, ""  # watching only: report, never block
    requests = run_dir / "mailbox" / "gate_requests"
    requests.mkdir(parents=True, exist_ok=True)
    time.sleep(2.0)  # let the watcher pick up the latest transcript lines
    target = _read_json(run_dir / "tower_state.json", {}).get("last_seq", 0)
    (requests / f"{agent}-{int(time.time() * 1000)}.json").write_text(
        json.dumps({"agent": agent, "target": target}), encoding="utf-8")
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = _read_json(run_dir / "tower_state.json", {})
        if st.get("reviewed_seq", 0) >= target or st.get("reviews", 0) >= st.get("max_reviews", 1 << 30):
            break
        time.sleep(2.0)
    issues = _read_json(run_dir / "issues.json", [])
    gate_state_p = run_dir / "mailbox" / "gate_state.json"
    gate_state = _read_json(gate_state_p, {})
    passed = set(gate_state.get(agent, []))
    blocking = [i for i in issues if i.get("status") == "open" and agent in i.get("agents", [])
                and i.get("key") not in passed]
    if not blocking:
        return 0, ""
    gate_state[agent] = sorted(passed | {i["key"] for i in blocking})
    gate_state_p.write_text(json.dumps(gate_state), encoding="utf-8")
    lines = []
    for i in blocking:
        mine = [m.get("text") for m in i.get("messages", []) if m.get("to") == agent]
        lines.append(f"- [{i['key']}] {i['title']}: {mine[0] if mine else i.get('resolution', '')}")
    return 2, ("Control Tower blocked this commit. Open coordination issues involve your work:\n"
               + "\n".join(lines) + "\nFix them, re-run your tests, then commit again.")


def hook_post(run_dir: Path, agent: str) -> str | None:
    """Returns JSON for Claude Code with any undelivered tower messages."""
    box = Path(run_dir) / "mailbox"
    src = box / f"{agent}.jsonl"
    if not src.exists():
        return None
    off_p = box / f"{agent}.offset"
    offset = int(off_p.read_text() or 0) if off_p.exists() else 0
    with src.open("rb") as f:
        f.seek(offset)
        data = f.read()
        new_offset = f.tell()
    msgs = [json.loads(l) for l in data.decode("utf-8", "replace").splitlines() if l.strip()]
    if not msgs:
        return None
    off_p.write_text(str(new_offset))
    with (box / f"{agent}.delivered.jsonl").open("a", encoding="utf-8") as f:
        for m in msgs:
            f.write(json.dumps(m) + "\n")
    text = "\n".join(f"[{m['key']}] {m['text']}" for m in msgs)
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "additionalContext": "Message from your tech lead (Control Tower), who can see every "
                             "agent's work:\n" + text}})


def ts_to_wall(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return time.time()
