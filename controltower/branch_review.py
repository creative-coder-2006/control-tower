"""`ct review`: check git branches against each other in one Savant request.

Works with branches from any tool (Claude Code, Cursor, Codex, Devin, people):
no hooks and no live session. The request holds the repository at the base,
every branch's diff against the base and each branch's commit messages, and
the same checker as the live tower verifies every quote the review relies on.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .bundle import Bundle, render_diffs, render_log
from .llm import APIError, estimate_tokens
from .repo import git, head_sha, render_snapshot, snapshot
from .review import INSTRUCTIONS, RESPONSE_FORMAT, TASK, parse_review
from .verify import Sources, verify_review

MAX_REQUEST_TOKENS = 3_600_000  # leave room in Savant's 4M window for the answer
FRESH = "(none: this is a fresh review of the branches as they are now)"


def _ids(n: int) -> list[str]:
    letters = [chr(ord("A") + i) for i in range(min(n, 26))]
    return letters + [f"Z{i}" for i in range(n - len(letters))]


def collect(repo: Path, base: str, branches: list[str], skip: tuple[str, ...] = ()) -> dict:
    """Everything the review reads, gathered from git."""
    repo = Path(repo)
    base_sha = head_sha(repo, base)
    names = dict(zip(_ids(len(branches)), branches))
    repo_files = snapshot(repo, base_sha, skip_paths=skip)
    diffs, events, seq = {}, [], 0
    for agent, branch in names.items():
        tip = head_sha(repo, branch)
        mb = git(["merge-base", base_sha, tip], repo).strip()
        diffs[agent] = git(["diff", "--no-color", mb, tip, "--"], repo)
        commits = git(["log", "--reverse", "--format=%H%x1f%s%x1f%b%x1e", f"{mb}..{tip}"], repo)
        records = [c.strip("\n").split("\x1f") for c in commits.split("\x1e") if c.strip()]
        seq += 1
        events.append({"seq": seq, "t": 0, "agent": agent, "kind": "task",
                       "title": f"Branch {branch}",
                       "text": f"Agent {agent} is the work on branch `{branch}` "
                               f"({len(records)} commit{'s' if len(records) != 1 else ''} since `{base}`)."})
        for rec in records:
            sha, subject, body = (rec + ["", "", ""])[:3]
            files = git(["diff-tree", "--no-commit-id", "--name-only", "-r", sha], repo).split()
            seq += 1
            events.append({"seq": seq, "t": 0, "agent": agent, "kind": "commit", "sha": sha,
                           "message": (subject + ("\n" + body.strip() if body.strip() else "")).strip(),
                           "files": files})
    return {"repo": repo, "base": base, "base_sha": base_sha, "names": names,
            "repo_files": repo_files, "diffs": diffs, "events": events}


def build_bundle(data: dict) -> Bundle:
    legend = "; ".join(f"Agent {a} = branch `{b}`" for a, b in data["names"].items())
    task = (TASK.format(agents=", ".join(data["names"]))
            + f"\n\nEach agent is a git branch: {legend}. Only the branches' diffs and commit "
              "messages are available, not their authors' sessions.")
    return Bundle(INSTRUCTIONS, render_snapshot(data["repo_files"]), render_log(data["events"]),
                  render_diffs(data["diffs"]), FRESH, task, base=data["base_sha"])


def review(data: dict, client, effort: str = "high") -> dict:
    """One Savant request, then the checker. Returns the verified findings, the
    rejected ones and the request's usage."""
    bundle = build_bundle(data)
    est = bundle.stats()["total"]
    if est > MAX_REQUEST_TOKENS:
        raise SystemExit(f"About {est:,} tokens is more than one request can hold. "
                         "Leave out big generated or vendored folders with --skip.")
    kwargs = dict(effort=effort, max_tokens=64_000, label="branch-review")
    t0 = time.time()
    try:
        res = client.complete(bundle.messages(), response_format=RESPONSE_FORMAT, **kwargs)
    except APIError as exc:
        if exc.status != 400:
            raise
        res = client.complete(bundle.messages(), **kwargs)
    parsed = parse_review(res.content)
    src = Sources.build(data["events"], data["diffs"], data["repo_files"])
    verified, rejected = verify_review(parsed, src)
    return {"verified": verified, "rejected": rejected, "notes": parsed.get("notes", ""),
            "prompt_tokens": res.prompt_tokens, "cached_tokens": res.cached_tokens,
            "completion_tokens": res.completion_tokens, "seconds": round(time.time() - t0, 1),
            "estimated_tokens": est}


def _who(agent: str, names: dict) -> str:
    return f"{agent} (`{names[agent]}`)" if agent in names else agent


def report_markdown(data: dict, result: dict, cost_usd: float | None = None) -> str:
    names = data["names"]
    lines = [f"# Control Tower review of `{Path(data['repo']).name}`", "",
             f"Base `{data['base']}` ({data['base_sha'][:10]}). Branches: "
             + ", ".join(f"{a} = `{b}`" for a, b in names.items()) + ".", "",
             f"One request: {result['prompt_tokens']:,} tokens "
             f"({result['cached_tokens']:,} from cache), {result['seconds']}s"
             + (f", ${cost_usd:.3f} at list price." if cost_usd is not None else "."), ""]
    found = result["verified"]
    if not found:
        lines += ["## No conflicts between the branches", "",
                  "Every finding the review made either held no cross-branch problem or failed "
                  "the quote check (listed below, if any)." if result["rejected"]
                  else "The review found nothing that doesn't fit together.", ""]
    else:
        lines += [f"## {len(found)} conflict{'s' if len(found) != 1 else ''} between branches", ""]
    for i, c in enumerate(found, 1):
        who = ", ".join(_who(a, names) for a in c.get("agents", []))
        lines += [f"### {i}. {c.get('title', '')}", "",
                  f"{c.get('severity', '')} · {c.get('kind', '').replace('_', ' ')} · {who}", ""]
        if c.get("why_tests_miss_it"):
            lines += [f"Why tests miss it: {c['why_tests_miss_it']}", ""]
        lines += ["Evidence, each quote checked word for word:", ""]
        for e in c.get("evidence", []):
            if e.get("verified", True):
                ref = e.get("located_ref") or e.get("ref", "")
                agent = ref.split(":", 1)[0]
                if agent in names:
                    ref = f"{names[agent]}:{ref.split(':', 1)[1]}" if ":" in ref else names[agent]
                lines.append(f"- `{ref}`: \"{e.get('quote', '')}\"")
        lines += ["", f"Resolution: {c.get('resolution', '')}", ""]
        msgs = [m for m in c.get("messages", []) if m.get("text")]
        if msgs:
            lines += ["What each branch should change:", ""]
            lines += [f"- {_who(m.get('to', ''), names)}: {m['text']}" for m in msgs]
            lines.append("")
    if result["rejected"]:
        lines += [f"## Findings the checker rejected ({len(result['rejected'])})", "",
                  "Their quotes could not be found in the sources they cite, so they are not "
                  "reported as conflicts.", ""]
        lines += [f"- {r.get('title', '')}" for r in result["rejected"]]
        lines.append("")
    return "\n".join(lines)


def save(out_dir: Path, data: dict, result: dict, report: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(report, encoding="utf-8")
    (out_dir / "review.json").write_text(json.dumps({
        "repo": str(data["repo"]), "base": data["base"], "base_sha": data["base_sha"],
        "branches": data["names"], **result}, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_dir


def token_estimate(data: dict) -> int:
    return estimate_tokens(build_bundle(data).messages())
