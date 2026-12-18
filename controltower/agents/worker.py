"""A built-in coding agent: a tool-calling loop on any OpenAI-compatible model
(Savant by default), working alone in its own git worktree. Every step goes
into the shared activity log the tower reads."""

from __future__ import annotations

import json
import threading
import traceback
from pathlib import Path

from ..events import EventLog
from ..llm import ChatClient
from ..repo import changed_files, commit_all
from .tools import TOOL_SPECS, Toolbox, ToolOutput

SYSTEM = """You are {agent}, a software engineer (an AI coding agent) on a team of {n} agents working in parallel on the {repo} repository. Each agent works alone in its own git branch and cannot see the others' work; the branches are merged when everyone finishes.

How to work:
- Be efficient: call several tools in one turn when you can (read a few files at once, run searches together).
- Explore just enough to understand the code you need, then implement your ticket completely.
- Add or update tests for your change and run them until they pass.
- Commit your work with a clear message, then call finish with a short summary.
- Stay within your ticket. Do not refactor unrelated code.

Messages from your product manager or your tech lead may arrive while you work. They are part of your requirements: follow them, and if a message changes something you already built, update it, re-run your tests and commit again."""

TECH_LEAD = "tech lead (Control Tower)"


class Worker(threading.Thread):
    def __init__(self, *, agent: str, ticket: dict, kickoff: str, repo_name: str, team_size: int,
                 worktree: Path, base_ref: str, base_files: dict[str, str], log: EventLog,
                 client: ChatClient, test_command: list[str], tower=None,
                 followups: list[dict] | None = None, max_steps: int = 30,
                 effort: str = "low", cache_key: str | None = None):
        super().__init__(name=f"agent-{agent}", daemon=True)
        self.agent = agent
        self.ticket = ticket
        self.kickoff = kickoff
        self.worktree = Path(worktree)
        self.base_ref = base_ref
        self.log = log
        self.client = client
        self.tower = tower
        self.followups = sorted(followups or [], key=lambda f: f.get("at_step", 1))
        self.max_steps = max_steps
        self.effort = effort
        self.cache_key = cache_key
        self.system = SYSTEM.format(agent=f"Agent {agent}", n=team_size, repo=repo_name)
        self.toolbox = Toolbox(self.worktree, base_files, test_command, self._commit)
        self.status = "starting"
        self.step = 0
        self.done = False
        self.error: str | None = None

    # -- commit through the tower's gate ---------------------------------
    def _commit(self, message: str) -> ToolOutput:
        if self.tower is not None:
            self.status = "waiting for tower"
            self.log.append(self.agent, "gate_wait", message=message)  # dashboard only
            allowed, why = self.tower.gate(self.agent)
            self.status = "working"
            if not allowed:
                self.log.append(self.agent, "commit_blocked", reason=why)
                return ToolOutput("COMMIT BLOCKED by your tech lead (Control Tower).\n" + why +
                                  "\nResolve this, re-run your tests, then call commit again.", ok=False)
        files = changed_files(self.worktree, self.base_ref)
        sha = commit_all(self.worktree, message, author=f"Agent {self.agent}")
        if not sha:
            return ToolOutput("Nothing new to commit.")
        self.log.append(self.agent, "commit", sha=sha, message=message, files=files)
        return ToolOutput(f"Committed {sha[:8]}: {message}")

    # -- main loop -------------------------------------------------------
    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:
            self.error = f"{exc!r}"
            self.status = "error"
            self.log.append(self.agent, "error", text=f"{exc!r}\n{traceback.format_exc()[-2000:]}")

    def _deliver(self, messages: list[dict], sender: str, text: str) -> None:
        messages.append({"role": "user", "content": f"[Message from your {sender}]\n{text}"})
        self.log.append(self.agent, "message", sender=sender, text=text)

    def _run(self) -> None:
        ticket_text = (f"{self.kickoff.strip()}\n\n# Your ticket: {self.ticket['title']}\n\n"
                       f"{self.ticket['text'].strip()}")
        self.log.append(self.agent, "task", title=self.ticket["title"], text=ticket_text)
        messages = [{"role": "system", "content": self.system},
                    {"role": "user", "content": ticket_text}]
        pending = list(self.followups)
        nudges = 0
        self.status = "working"
        for step in range(1, self.max_steps + 1):
            self.step = step
            while pending and pending[0].get("at_step", 1) <= step:
                fu = pending.pop(0)
                self._deliver(messages, fu.get("sender", "product manager"), fu["text"])
            if self.tower is not None:
                for text in self.tower.drain(self.agent):
                    self._deliver(messages, TECH_LEAD, text)
            self.status = "thinking"
            res = self.client.complete(messages, tools=TOOL_SPECS, effort=self.effort,
                                       cache_key=self.cache_key, label=f"agent-{self.agent}",
                                       meta={"agent": self.agent, "step": step})
            self.status = "working"
            self.log.append(self.agent, "assistant", text=res.content, reasoning=res.reasoning,
                            step=step, prompt_tokens=res.prompt_tokens,
                            cached_tokens=res.cached_tokens, completion_tokens=res.completion_tokens,
                            latency_s=res.latency)
            if not res.tool_calls:
                messages.append({"role": "assistant", "content": res.content or ""})
                nudges += 1
                if nudges > 2:
                    break
                messages.append({"role": "user", "content":
                                 "Keep going with the tools. When the ticket is done and committed, call finish."})
                continue
            nudges = 0
            messages.append({"role": "assistant", "content": res.content or "",
                             "tool_calls": [{"id": c["id"], "type": "function",
                                             "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                            for c in res.tool_calls]})
            for call in res.tool_calls:
                args = _parse_args(call["arguments"])
                self.log.append(self.agent, "tool_call", name=call["name"], args=args,
                                call_id=call["id"], step=step)
                self.status = "testing" if call["name"] == "run_tests" else "working"
                out = self.toolbox.call(call["name"], args)
                self.log.append(self.agent, "tool_result", name=call["name"], call_id=call["id"],
                                ok=out.ok, output=out.text, step=step, **out.extra)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": out.text})
            if self.toolbox.finished_summary is not None:
                self.done = True
                break
        if not self.done:
            # out of steps: keep whatever was built so the merge still sees it
            sha = commit_all(self.worktree, f"Agent {self.agent}: work in progress (step limit)",
                             author=f"Agent {self.agent}")
            if sha:
                self.log.append(self.agent, "commit", sha=sha, message="work in progress (step limit)",
                                files=changed_files(self.worktree, self.base_ref))
        self.log.append(self.agent, "finish",
                        summary=self.toolbox.finished_summary or "stopped at the step limit")
        self.status = "done"


def _parse_args(raw: str) -> dict:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {"value": val}
    except json.JSONDecodeError:
        # some models emit trailing text after the JSON object
        end = raw.rfind("}")
        if end > 0:
            try:
                return json.loads(raw[:end + 1])
            except json.JSONDecodeError:
                pass
        return {"_raw": raw}
