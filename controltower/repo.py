"""Git helpers: repository snapshots, agent worktrees, diffs and merges."""

from __future__ import annotations

import io
import re
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS = (".git/", ".github/", "node_modules/", "__pycache__/")
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf", ".zip", ".gz",
            ".db", ".sqlite", ".woff", ".woff2", ".ttf", ".pyc", ".lock"}


def git(args: list[str], cwd: Path | str, check: bool = True, timeout: float = 300) -> str:
    proc = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}:\n{proc.stderr.strip()}")
    return proc.stdout


def head_sha(repo: Path | str, ref: str = "HEAD") -> str:
    return git(["rev-parse", ref], repo).strip()


def prepare_base_repo(repo: Path | str) -> None:
    """Check the base clone out with LF line endings so every diff is clean,
    and allow paths over 260 characters (worktrees nest deep on Windows)."""
    if git(["config", "--get", "core.longpaths"], repo, check=False).strip() != "true":
        git(["config", "core.longpaths", "true"], repo)
    if git(["config", "--get", "core.autocrlf"], repo, check=False).strip() != "false":
        git(["config", "core.autocrlf", "false"], repo)
        git(["rm", "--cached", "-r", "-q", "."], repo)
        git(["reset", "--hard", "-q"], repo)


# -- snapshot ------------------------------------------------------------

def snapshot(repo: Path | str, ref: str = "HEAD", max_file_bytes: int = 400_000,
             skip_paths: tuple[str, ...] = ()) -> dict[str, str]:
    """All text files at `ref`, read straight from git (independent of checkout)."""
    data = subprocess.run(["git", "archive", "--format=tar", ref], cwd=str(repo),
                          capture_output=True, timeout=300, check=True).stdout
    files: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.size > max_file_bytes:
                continue
            name = m.name
            if (any(name.startswith(d) or f"/{d}" in name for d in SKIP_DIRS)
                    or Path(name).suffix.lower() in SKIP_EXT
                    or any(name.startswith(p) for p in skip_paths)):
                continue
            raw = tar.extractfile(m).read()
            if b"\x00" in raw:
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            files[name] = text.replace("\r\n", "\n")
    return dict(sorted(files.items()))


def number_lines(text: str, start: int = 1) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return "\n".join(f"{i}| {line}" for i, line in enumerate(lines, start))


def render_snapshot(files: dict[str, str]) -> str:
    parts = []
    for path, text in files.items():
        n = text.count("\n") + (0 if text.endswith("\n") else 1)
        parts.append(f"=== FILE repo:{path} ({n} lines) ===\n{number_lines(text)}")
    return "\n\n".join(parts)


# -- worktrees -----------------------------------------------------------

def add_worktree(repo: Path | str, dest: Path | str, branch: str, ref: str) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    git(["worktree", "add", "-f", "-B", branch, str(dest), ref], repo)
    return dest


def remove_worktree(repo: Path | str, dest: Path | str) -> None:
    git(["worktree", "remove", "--force", str(dest)], repo, check=False)


def commit_all(worktree: Path | str, message: str, author: str) -> str | None:
    git(["add", "-A"], worktree)
    if not git(["status", "--porcelain"], worktree).strip():
        return None
    email = re.sub(r"[^a-z0-9]+", "-", author.lower()).strip("-") + "@control-tower.local"
    git(["-c", f"user.name={author}", "-c", f"user.email={email}",
         "commit", "-q", "--no-verify", "-m", message], worktree)
    return head_sha(worktree)


def changed_files(worktree: Path | str, base_ref: str) -> list[str]:
    git(["add", "-A", "-N"], worktree, check=False)
    out = git(["diff", "--name-only", base_ref], worktree, check=False)
    return [l for l in out.splitlines() if l.strip()]


def diff_vs_base(worktree: Path | str, base_ref: str) -> str:
    """Committed and uncommitted changes (new files included) against base."""
    git(["add", "-A", "-N"], worktree, check=False)
    return git(["diff", "--no-color", "--no-ext-diff", "-U3", base_ref, "--",
                ".", ":(exclude)*.pyc", ":(exclude)**/__pycache__/**"], worktree, check=False)


# -- diff parsing --------------------------------------------------------

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileDiff:
    path: str
    lines: list[tuple[str, int | None, str]] = field(default_factory=list)  # (sign, new_no, text)
    new_file: bool = False
    deleted: bool = False


def parse_diff(diff: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    new_no = 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            cur = FileDiff(path=m.group(2) if m else line[11:])
            files.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur.new_file = True
        elif line.startswith("deleted file mode"):
            cur.deleted = True
        elif line.startswith("--- ") or line.startswith("+++ ") or line.startswith("index "):
            continue
        elif line.startswith("@@"):
            m = HUNK.match(line)
            new_no = int(m.group(3)) if m else 0
            cur.lines.append(("@", None, line))
        elif line.startswith("+"):
            cur.lines.append(("+", new_no, line[1:]))
            new_no += 1
        elif line.startswith("-"):
            cur.lines.append(("-", None, line[1:]))
        elif line.startswith(" "):
            cur.lines.append((" ", new_no, line[1:]))
            new_no += 1
        elif line.startswith("\\"):
            continue
    return files


def render_diff(agent: str, diff: str) -> str:
    """Unified diff annotated with new-side line numbers, so the tower can cite
    `<agent>:<path>:<line>`."""
    out = []
    for fd in parse_diff(diff):
        status = " (new file)" if fd.new_file else " (deleted)" if fd.deleted else ""
        out.append(f"=== DIFF {agent}:{fd.path}{status} ===")
        for sign, no, text in fd.lines:
            if sign == "@":
                out.append(text)
            elif sign == "-":
                out.append(f"     -| {text}")
            else:
                out.append(f"{no:>5}{'+' if sign == '+' else ' '}| {text}")
    return "\n".join(out)


def diff_index(agent: str, diff: str) -> dict[str, dict[int, str]]:
    """{path: {new_line_no: text}} for every added or context line."""
    idx: dict[str, dict[int, str]] = {}
    for fd in parse_diff(diff):
        lines = idx.setdefault(fd.path, {})
        for sign, no, text in fd.lines:
            if no is not None and sign in "+ ":
                lines[no] = text
    return idx


# -- merge ---------------------------------------------------------------

@dataclass
class MergeResult:
    worktree: Path
    merged: list[str] = field(default_factory=list)
    conflicts: dict[str, list[str]] = field(default_factory=dict)   # textual conflicts git reported
    resolved: dict[str, list[str]] = field(default_factory=dict)    # ...that the resolver fixed
    failed: list[str] = field(default_factory=list)                 # branches left out


def merge_branches(repo: Path | str, base_ref: str, branches: list[tuple[str, str]],
                   dest: Path | str, branch_name: str, resolver=None) -> MergeResult:
    """Merge each branch in turn. Textual conflicts (both agents edited the same
    lines) go to `resolver(path, text_with_markers) -> text`, which keeps both
    sides; semantic conflicts are left alone for the probes to find."""
    dest = Path(dest)
    if dest.exists():
        remove_worktree(repo, dest)
        import shutil
        shutil.rmtree(dest, ignore_errors=True)
    git(["worktree", "prune"], repo, check=False)  # forget half-created worktrees
    dest = add_worktree(repo, dest, branch_name, base_ref)
    result = MergeResult(worktree=dest)
    ident = ["-c", "user.name=Control Tower", "-c", "user.email=tower@control-tower.local"]
    for agent, branch in branches:
        proc = subprocess.run(["git", *ident, "merge", "--no-ff", "--no-edit", branch],
                              cwd=str(dest), capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            result.merged.append(agent)
            continue
        files = git(["diff", "--name-only", "--diff-filter=U"], dest, check=False).split()
        result.conflicts[agent] = files
        ok = resolver is not None and bool(files)
        for f in files if ok else []:
            p = dest / f
            fixed = resolver(f, p.read_text(encoding="utf-8", errors="replace"))
            if not fixed or "<<<<<<<" in fixed or ">>>>>>>" in fixed:
                ok = False
                break
            with p.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(fixed)
        if ok:
            git(["add", "--", *files], dest)
            done = subprocess.run(["git", *ident, "commit", "-q", "--no-edit"], cwd=str(dest),
                                  capture_output=True, text=True)
            if done.returncode == 0:
                result.merged.append(agent)
                result.resolved[agent] = files
                continue
        git(["merge", "--abort"], dest, check=False)
        result.failed.append(agent)
    return result


MERGE_SYSTEM = ("You resolve one git merge conflict. Two engineers changed the same region of a "
                "file independently. You get the lines just before the conflict, OURS, THEIRS and "
                "the lines just after. Reply with the lines that replace the conflict block: keep "
                "BOTH sides' additions and changes (for example both new functions, both new "
                "commands, both entries in a list), adjusting only what is needed for both to "
                "coexist. Do not fix, redesign or reconcile their logic beyond the textual "
                "conflict. Reply with those lines only: no markers, no fences, no commentary.")

CONFLICT_BLOCK = re.compile(r"^<<<<<<< [^\n]*\n(.*?)^=======\n(.*?)^>>>>>>> [^\n]*(?:\n|$)", re.S | re.M)


def _strip_fences(text: str) -> str:
    m = re.match(r"^\s*```[a-zA-Z0-9]*\n(.*?)\n```\s*$", text, re.S)
    return m.group(1) if m else text


def resolve_conflicts(path: str, text: str, ask) -> str | None:
    """Replace every conflict block with `ask(prompt) -> merged lines`. Only the
    blocks are rewritten, so even a huge file costs a few hundred tokens."""
    out, pos = [], 0
    for m in CONFLICT_BLOCK.finditer(text):
        before = text[max(0, m.start() - 2000):m.start()]
        after = text[m.end():m.end() + 2000]
        prompt = (f"File: {path}\n\n--- BEFORE (unchanged) ---\n{before}\n--- OURS ---\n{m.group(1)}"
                  f"--- THEIRS ---\n{m.group(2)}--- AFTER (unchanged) ---\n{after}")
        merged = ask(prompt)
        if merged is None:
            return None
        merged = _strip_fences(merged).strip("\n")
        out.append(text[pos:m.start()])
        out.append(merged + "\n" if merged else "")
        pos = m.end()
    if not out:
        return None
    out.append(text[pos:])
    return "".join(out)


def llm_resolver(client):
    def ask(prompt: str) -> str | None:
        res = client.complete([{"role": "system", "content": MERGE_SYSTEM},
                               {"role": "user", "content": prompt}],
                              effort="low", label="merge-resolver", max_tokens=32_000)
        return res.content or None

    def resolve(path: str, text: str) -> str | None:
        return resolve_conflicts(path, text, ask)
    return resolve
