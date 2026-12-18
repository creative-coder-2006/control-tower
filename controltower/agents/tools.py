"""Tools for the built-in coding agents. Every path is confined to the agent's
own worktree."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..repo import git

MAX_READ_LINES = 2000
MAX_SEARCH_RESULTS = 80
MAX_TEST_OUTPUT = 8000


def _fn(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props, "required": required}}}


TOOL_SPECS = [
    _fn("list_files", "List files in the repository (or under a directory).",
        {"path": {"type": "string", "description": "Directory, default '.'"}}, []),
    _fn("read_files", "Read up to 4 files (or line ranges) in one call. Output has line numbers.",
        {"files": {"type": "array", "items": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"}}, "required": ["path"]}}}, ["files"]),
    _fn("search", "Regex search across the repository. Returns path:line: text.",
        {"pattern": {"type": "string"}, "path": {"type": "string", "description": "Directory or file, default '.'"}},
        ["pattern"]),
    _fn("write_file", "Create or overwrite a file with the given content.",
        {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _fn("edit_file", "Replace one exact occurrence of old_text with new_text in a file.",
        {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
        ["path", "old_text", "new_text"]),
    _fn("run_tests", "Run the test suite or one test file/target (pytest syntax).",
        {"target": {"type": "string", "description": "e.g. tests/test_cli.py or tests/test_cli.py::test_name"}}, []),
    _fn("commit", "Commit all your current changes to your branch.",
        {"message": {"type": "string"}}, ["message"]),
    _fn("finish", "Finish your ticket. Call this once your work is committed.",
        {"summary": {"type": "string"}}, ["summary"]),
]


@dataclass
class ToolOutput:
    text: str
    ok: bool = True
    extra: dict = field(default_factory=dict)


class Toolbox:
    def __init__(self, worktree: Path, base_files: dict[str, str], test_command: list[str],
                 commit_fn: Callable[[str], ToolOutput], test_timeout: float = 900):
        self.root = Path(worktree).resolve()
        self.base_files = base_files
        self.test_command = test_command
        self.commit_fn = commit_fn
        self.test_timeout = test_timeout
        self.finished_summary: str | None = None

    # -- helpers ---------------------------------------------------------
    def _path(self, rel: str) -> Path:
        rel = (rel or ".").replace("\\", "/").lstrip("/")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ValueError(f"path outside the repository: {rel}")
        if ".git" in p.relative_to(self.root).parts:
            raise ValueError("the .git directory is off limits")
        return p

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def _files(self, under: Path) -> list[Path]:
        out = git(["ls-files", "--cached", "--others", "--exclude-standard"], self.root, check=False)
        files = []
        for line in out.splitlines():
            p = (self.root / line).resolve()
            if (p == under or under in p.parents) and p.is_file():
                files.append(p)
        return sorted(files)

    # -- dispatch --------------------------------------------------------
    def call(self, name: str, args: dict) -> ToolOutput:
        try:
            fn = getattr(self, f"t_{name}", None)
            if fn is None:
                return ToolOutput(f"Unknown tool {name!r}.", ok=False)
            return fn(**(args or {}))
        except TypeError as exc:
            return ToolOutput(f"Bad arguments for {name}: {exc}", ok=False)
        except (ValueError, OSError, RuntimeError) as exc:
            return ToolOutput(f"{name} failed: {exc}", ok=False)

    # -- tools -----------------------------------------------------------
    def t_list_files(self, path: str = ".") -> ToolOutput:
        under = self._path(path)
        files = [self._rel(p) for p in self._files(under)]
        shown = files[:400]
        more = f"\n... and {len(files) - 400} more" if len(files) > 400 else ""
        return ToolOutput("\n".join(shown) + more if shown else "(no files)")

    def t_read_files(self, files: list) -> ToolOutput:
        chunks, reads = [], []
        for spec in (files or [])[:4]:
            if isinstance(spec, str):
                spec = {"path": spec}
            p = self._path(spec.get("path", ""))
            rel = self._rel(p)
            if not p.is_file():
                chunks.append(f"=== {rel}: no such file ===")
                continue
            text = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines = lines[:-1]
            start = max(1, int(spec.get("start_line") or 1))
            end = int(spec.get("end_line") or len(lines))
            end = min(end, len(lines), start + MAX_READ_LINES - 1)
            body = "\n".join(f"{i}| {lines[i - 1]}" for i in range(start, end + 1))
            more = f"\n(lines {end + 1}-{len(lines)} not shown)" if end < len(lines) else ""
            chunks.append(f"=== {rel} (lines {start}-{end} of {len(lines)}) ===\n{body}{more}")
            same = self.base_files.get(rel) is not None and self.base_files[rel] == text
            reads.append({"path": rel, "start": start, "end": end, "same_as_base": same})
        return ToolOutput("\n\n".join(chunks) or "(nothing read)", extra={"reads": reads})

    def t_search(self, pattern: str, path: str = ".") -> ToolOutput:
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            return ToolOutput(f"Bad regex: {exc}", ok=False)
        under = self._path(path)
        targets = [under] if under.is_file() else self._files(under)
        hits = []
        for p in targets:
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(text.split("\n"), 1):
                if rx.search(line):
                    hits.append(f"{self._rel(p)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= MAX_SEARCH_RESULTS:
                        return ToolOutput("\n".join(hits) + "\n(results truncated)")
        return ToolOutput("\n".join(hits) if hits else "(no matches)")

    def t_write_file(self, path: str, content: str) -> ToolOutput:
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        existed = p.exists()
        with p.open("w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        return ToolOutput(f"{'Overwrote' if existed else 'Created'} {self._rel(p)} "
                          f"({content.count(chr(10)) + 1} lines)")

    def t_edit_file(self, path: str, old_text: str, new_text: str) -> ToolOutput:
        p = self._path(path)
        if not p.is_file():
            return ToolOutput(f"No such file: {path}", ok=False)
        text = p.read_text(encoding="utf-8").replace("\r\n", "\n")
        count = text.count(old_text) if old_text else 0
        if count == 0:
            return ToolOutput("old_text was not found. Read the file again and copy the exact text.", ok=False)
        if count > 1:
            return ToolOutput(f"old_text appears {count} times; include more surrounding lines.", ok=False)
        with p.open("w", encoding="utf-8", newline="\n") as f:
            f.write(text.replace(old_text, new_text, 1))
        return ToolOutput(f"Edited {self._rel(p)}")

    def t_run_tests(self, target: str = "") -> ToolOutput:
        targets = shlex.split(target, posix=True) if target else ["tests"]
        cmd = []
        for part in self.test_command:  # "{target}" may expand to several paths
            cmd.extend(targets if part == "{target}" else [part.replace("{target}", target or "tests")])
        env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        try:
            proc = subprocess.run(cmd, cwd=str(self.root), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=self.test_timeout, env=env)
        except subprocess.TimeoutExpired:
            return ToolOutput(f"Tests timed out after {self.test_timeout:.0f}s.", ok=False)
        out = (proc.stdout + proc.stderr).strip()
        if len(out) > MAX_TEST_OUTPUT:
            out = "[... earlier output omitted ...]\n" + out[-MAX_TEST_OUTPUT:]
        return ToolOutput(f"exit code {proc.returncode}\n{out}", ok=proc.returncode == 0)

    def t_commit(self, message: str) -> ToolOutput:
        return self.commit_fn(message)

    def t_finish(self, summary: str) -> ToolOutput:
        self.finished_summary = summary
        return ToolOutput("Finished.")
