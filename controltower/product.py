"""The everyday commands: ct init, doctor, demo, team, up, merge, review.

Nothing here rewrites a user's repository: agents work in their own git
worktrees on `ct/<team>/<agent>` branches, merges happen on a separate
`ct/<team>/merged` branch, and the user decides what to bring back."""

from __future__ import annotations

import dataclasses
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .config import (CACHE, CONFIG_FILE, HOME, IN_REPO, RUNS, WORKTREES, api_key_source,
                     save_config, settings)

OK, WARN, BAD = "ok", "!!", "XX"


def _say(status: str, text: str, fix: str = "") -> None:
    print(f"  [{status}] {text}" + (f"\n         {fix}" if fix else ""))


def _run(cmd: list[str], cwd: Path | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def repo_root(path: Path | str | None = None) -> Path:
    """The git repository containing `path` (default: the current folder)."""
    where = Path(path or Path.cwd()).resolve()
    try:
        proc = _run(["git", "rev-parse", "--show-toplevel"], cwd=where)
    except FileNotFoundError:
        raise SystemExit("git is not installed or not on PATH.")
    if proc.returncode != 0:
        raise SystemExit(f"{where} is not inside a git repository. Run this inside your project "
                         "(or pass --repo PATH).")
    return Path(proc.stdout.strip()).resolve()


def _git_dir(repo: Path) -> Path:
    out = _run(["git", "rev-parse", "--git-common-dir"], cwd=repo).stdout.strip()
    p = Path(out)
    return p if p.is_absolute() else (repo / p).resolve()


def _need_key() -> "settings":
    s = settings()
    if not s.api_key:
        raise SystemExit("No SubQ API key yet. Run `ct init` (or set SUBQ_API_KEY).")
    return s


def check_key(s) -> tuple[bool, str]:
    """Two tiny calls: Snap and Savant. Returns (ok, message)."""
    from .llm import Ledger, build_clients
    try:
        savant, _, snap = build_clients(s, Ledger([CACHE / "usage.jsonl"]))
        t = time.time()
        snap.decide("The sky is blue.", {"q": {"type": "noul", "instructions": "Is the sky blue?"}})
        t_snap = time.time() - t
        t = time.time()
        res = savant.complete([{"role": "user", "content": "Reply with exactly: ready"}],
                              effort="low", max_tokens=32)
        return True, (f"Snap answered in {t_snap:.1f}s and Savant in {time.time() - t:.1f}s "
                      f"({(res.content or '').strip()!r}).")
    except Exception as exc:  # noqa: BLE001 - report any failure to the user
        return False, f"The key did not work: {str(exc)[:300]}"


# -- ct init / doctor ---------------------------------------------------------

def cmd_init(a) -> int:
    if a.api_key_stdin:
        key = sys.stdin.readline().strip()
    elif os.environ.get("SUBQ_API_KEY") and not a.prompt:
        key = os.environ["SUBQ_API_KEY"].strip()
        print("Using the key in the SUBQ_API_KEY environment variable.")
    else:
        print("Control Tower needs a SubQ API key (create one at https://console.subq.ai).")
        print(f"It will be saved to {CONFIG_FILE}, readable only by your account.")
        key = getpass.getpass("SubQ API key (input hidden): ").strip()
    if not key:
        print("No key entered; nothing saved.")
        return 1
    if not a.no_check:
        s = dataclasses.replace(settings(), api_key=key, worker_api_key=key)
        ok, msg = check_key(s)
        print(msg)
        if not ok:
            print("Not saved. Check the key and run `ct init` again.")
            return 1
    path = save_config({"api_key": key})
    print(f"Saved to {path}.")
    print("Next: `ct doctor` to check the rest, then `ct demo`, or `ct team new` inside your repo.")
    return 0


def cmd_doctor(a) -> int:
    print("Control Tower setup check\n")
    bad = 0
    v = sys.version_info
    if v >= (3, 10):
        _say(OK, f"Python {v.major}.{v.minor}.{v.micro}")
    else:
        bad += 1
        _say(BAD, f"Python {v.major}.{v.minor} is too old", "Control Tower needs Python 3.10 or newer.")
    git_v = shutil.which("git") and _run(["git", "--version"]).stdout.strip()
    if git_v:
        _say(OK, git_v)
    else:
        bad += 1
        _say(BAD, "git not found", "Install git and make sure it is on PATH.")
    src = api_key_source()
    if src:
        _say(OK, f"SubQ API key found ({src})")
    else:
        bad += 1
        _say(BAD, "no SubQ API key", "Run `ct init`.")
    if a.online and src:
        ok, msg = check_key(settings())
        _say(OK if ok else BAD, msg)
        bad += not ok
    where = f"inside this checkout ({RUNS.parent})" if IN_REPO else str(HOME)
    _say(OK, f"runs and worktrees are kept {'' if IN_REPO else 'in '}{where}")
    claude = shutil.which("claude")
    if claude:
        ver = _run([claude, "--version"]).stdout.strip()
        _say(OK, f"Claude Code {ver}",
             "Live mode works with it. If sessions fail with an authentication error, "
             "run `claude` once and type /login.")
    else:
        _say(WARN, "Claude Code not found",
             "Needed only for live teams (`ct team`, `ct up`); `ct review` and `ct demo` work without it.")
    has_pytest = _run([sys.executable, "-m", "pytest", "--version"]).returncode == 0
    _say(OK if has_pytest else WARN, "pytest " + ("available" if has_pytest else "not installed"),
         "" if has_pytest else "Only `ct demo` needs it: pip install pytest (pipx: pipx inject control-tower pytest).")
    try:
        root = repo_root()
        _say(OK, f"this folder is in a git repository ({root.name}): ready for `ct team new` or `ct review`")
    except SystemExit:
        _say(WARN, "this folder is not in a git repository",
             "Run `ct team new` and `ct review` inside your project.")
    print("\nAll set." if not bad else f"\n{bad} problem{'s' if bad > 1 else ''} to fix first.")
    return 0 if not bad else 1


# -- ct demo ----------------------------------------------------------------

def _open_later(url: str, delay: float = 2.0) -> None:
    threading.Timer(delay, lambda: webbrowser.open(url)).start()


def free_port(start: int) -> int:
    import socket
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"No free port between {start} and {start + 49}.")


def cmd_demo(a) -> int:
    from .runner import run_scenario
    from .scenario import load
    _need_key()
    if _run([sys.executable, "-m", "pytest", "--version"]).returncode != 0:
        print("The demo's toy app runs its tests with pytest, which isn't installed here.\n"
              "Install it with `pip install pytest` (pipx: `pipx inject control-tower pytest`).")
        return 1
    port = free_port(a.port)
    run_id = f"demo-{time.strftime('%Y%m%d-%H%M%S')}"
    print("Two agents get tickets that quietly collide: one is asked to store a timestamp as epoch\n"
          "milliseconds, the other filters it as an ISO string. Watch the tower catch it, message\n"
          "both agents and hold the commit until it's fixed. Takes about 5 to 20 minutes.\n")
    if not a.no_browser:
        _open_later(f"http://localhost:{port}/?run={run_id}")
    run_dir = run_scenario(load("shakeout"), mode=a.mode, run_id=run_id, serve=True, port=port)
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    o = summary["outcome"]
    print(f"\nMerged: {', '.join(o['merged'])}. Visible tests pass: {o['visible_tests']['passed']}. "
          f"Hidden probe: {o['probes'].get('passed')}/{o['probes'].get('total')}.")
    if a.exit:
        return 0
    print(f"The dashboard keeps serving at http://localhost:{port}/?run={run_id}. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0


# -- teams ------------------------------------------------------------------

AGENT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,23}$")


def parse_tickets(path: Path) -> dict[str, dict]:
    """A markdown file with one `## <agent>: <title>` section per agent (the
    text below the heading is the ticket), or JSON {agent: text}."""
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("{"):
        return {k: {"title": str(v).split("\n")[0][:80], "text": str(v)} for k, v in json.loads(text).items()}
    tickets: dict[str, dict] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            head = m.group(1)
            agent, _, title = head.partition(":")
            agent = agent.strip()
            if not AGENT_NAME.match(agent):
                agent, title = chr(ord("A") + len(tickets)), head
            current = agent
            tickets[current] = {"title": (title or head).strip(), "text": ""}
        elif current:
            tickets[current]["text"] += line + "\n"
    for t in tickets.values():
        t["text"] = t["text"].strip()
    return tickets


def teams() -> list[tuple[Path, dict]]:
    out = []
    if RUNS.exists():
        for d in RUNS.iterdir():
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if meta.get("kind") == "team" or meta.get("scenario") == "claude-code":
                out.append((d, meta))
    return sorted(out, key=lambda x: x[1].get("created", 0), reverse=True)


def find_team(team_id: str | None) -> tuple[Path, dict]:
    if team_id:
        d = RUNS / team_id
        if not (d / "meta.json").exists():
            raise SystemExit(f"No team called {team_id}. `ct team list` shows them.")
        return d, json.loads((d / "meta.json").read_text(encoding="utf-8"))
    all_teams = teams()
    if not all_teams:
        raise SystemExit("No team yet. Run `ct team new` inside your repository.")
    try:
        here = repo_root()
        mine = [t for t in all_teams if Path(t[1].get("repo_path", "")).resolve() == here]
        if mine:
            return mine[0]
    except SystemExit:
        pass
    return all_teams[0]


def create_team(repo: Path, agents: list[str], base: str = "HEAD", team_id: str | None = None,
                tickets: dict | None = None, test_command: str | None = None,
                mode: str = "active", skip: list[str] | None = None) -> tuple[Path, dict]:
    from .adapters.claude_code import install_hooks
    from .repo import add_worktree, head_sha
    for a_ in agents:
        if not AGENT_NAME.match(a_):
            raise SystemExit(f"Agent names are letters, digits, - and _ (got {a_!r}).")
    if len(set(agents)) != len(agents):
        raise SystemExit("Agent names must be different.")
    base_sha = head_sha(repo, base)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", repo.name).strip("-").lower() or "team"
    team_id = team_id or f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}"
    run_dir = RUNS / team_id
    if run_dir.exists():
        raise SystemExit(f"A team called {team_id} already exists.")
    taken = [f"ct/{team_id}/{a_}" for a_ in agents
             if _run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/ct/{team_id}/{a_}"],
                     cwd=repo).returncode == 0]
    if taken:
        raise SystemExit(f"Branch {taken[0]} already exists in {repo.name}; pick another --id "
                         "(or delete the old branches).")
    (run_dir / "mailbox").mkdir(parents=True)
    exclude = _git_dir(repo) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if ".claude/settings.local.json" not in (exclude.read_text(encoding="utf-8") if exclude.exists() else ""):
        with exclude.open("a", encoding="utf-8") as f:
            f.write("\n# Control Tower hooks in agent worktrees\n.claude/settings.local.json\n")
    worktrees = {}
    for agent in agents:
        wt = WORKTREES / team_id / agent
        add_worktree(repo, wt, f"ct/{team_id}/{agent}", base_sha)
        install_hooks(wt, run_dir, agent)
        worktrees[agent] = str(wt)
    tickets = tickets or {}
    meta = {"run_id": team_id, "kind": "team", "scenario": "claude-code",
            "title": f"{repo.name}: team of {len(agents)}", "mode": mode, "repo_path": str(repo),
            "base": base, "base_ref": base_sha, "agents": agents, "worktrees": worktrees,
            "tickets": {k: v["title"] for k, v in tickets.items() if k in worktrees},
            "ticket_texts": {k: v["text"] for k, v in tickets.items() if k in worktrees},
            "test_command": test_command, "created": time.time(), "snapshot_skip": list(skip or [])}
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return run_dir, meta


def cmd_team_new(a) -> int:
    repo = repo_root(a.repo)
    tickets = parse_tickets(Path(a.tickets)) if a.tickets else {}
    if a.names:
        agents = [n.strip() for n in a.names.split(",") if n.strip()]
    elif tickets:
        agents = list(tickets)
    else:
        agents = [chr(ord("A") + i) for i in range(a.agents)]
    if not 1 <= len(agents) <= 10:
        raise SystemExit("A team has 1 to 10 agents (SubQ allows 10 requests in flight at once).")
    dirty = _run(["git", "status", "--porcelain"], cwd=repo).stdout.strip()
    if dirty:
        print("Note: your working copy has uncommitted changes. Agents start from the last commit "
              f"of {a.base}, without them.\n")
    run_dir, meta = create_team(repo, agents, base=a.base, team_id=a.id, tickets=tickets,
                                test_command=a.test, mode=a.mode, skip=getattr(a, "skip", None))
    print(f"Team {meta['run_id']} is ready: {len(agents)} agents on {repo.name} "
          f"(from {a.base}, {meta['base_ref'][:10]}).\n")
    print("1. Start the tower (keep it running):\n     ct up\n")
    print("2. Start one Claude Code session per agent, each in its own folder and terminal:")
    for agent, wt in meta["worktrees"].items():
        title = meta["tickets"].get(agent)
        print(f"\n     Agent {agent}" + (f": {title}" if title else ""))
        print(f"       cd \"{wt}\"\n       claude")
    if meta["tickets"]:
        print("\n   Paste each agent's ticket as its first message (they're in the tickets file),"
              "\n   or let `ct up --launch` start headless sessions with them.")
    print("\n   Each works on its own branch (ct/<team>/<agent>). The tower holds `git commit`\n"
          "   until it has reviewed the latest work, and sends each session its messages.")
    print("\n3. When they're done:\n     ct merge" + ("" if a.test else ' --test "<your test command>"'))
    return 0


def cmd_team_list(a) -> int:
    rows = teams()
    if not rows:
        print("No teams yet. Run `ct team new` inside your repository.")
        return 0
    for d, meta in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(meta.get("created", 0)))
        merged = (d / "summary.json").exists()
        print(f"{meta['run_id']:<40} {when}  {len(meta.get('agents', []))} agents  "
              f"{Path(meta.get('repo_path', '')).name}{'  (merged)' if merged else ''}")
    return 0


# -- ct up --------------------------------------------------------------------

def _drop_finish_events(path: Path) -> bool:
    """A team's tower can be stopped and started again; its log must not end
    the dashboard's live stream at the earlier stop."""
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = []
    for line in lines:
        try:
            if json.loads(line).get("kind") == "run_finished":
                continue
        except ValueError:
            pass
        kept.append(line)
    if len(kept) == len(lines):
        return False
    path.write_text("".join(l + "\n" for l in kept), encoding="utf-8")
    return True


def tower_running(run_dir: Path) -> bool:
    try:
        return time.time() - (run_dir / "tower.alive").stat().st_mtime < 20
    except OSError:
        return False


def start_tower(run_dir: Path, meta: dict, mode: str):
    """The tower and the transcript watcher for a team; returns (stop, ledger)."""
    from .adapters.claude_code import Watcher
    from .events import EventLog
    from .llm import Ledger, build_clients
    from .repo import diff_vs_base, snapshot
    from .tower import Tower
    s = _need_key()
    ledger = Ledger([CACHE / "usage.jsonl", run_dir / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    savant, _, snap = build_clients(s, ledger)
    repo, base = Path(meta["repo_path"]), meta["base_ref"]
    worktrees = {k: Path(v) for k, v in meta["worktrees"].items()}
    repo_files = snapshot(repo, base, skip_paths=tuple(meta.get("snapshot_skip", [])))
    restarted = _drop_finish_events(run_dir / "events.jsonl")  # the dashboard stops at one
    log = EventLog(run_dir / "events.jsonl")
    if not any(e.get("kind") == "run_started" for e in log.snapshot()):
        log.append("tower", "run_started", scenario=meta["scenario"], title=meta["title"], mode=mode,
                   base_ref=base, agents=meta["agents"], tickets=meta.get("tickets", {}),
                   repo_files=len(repo_files))
    elif restarted:
        log.append("tower", "note", text="tower restarted")
    tower = Tower(log=log, run_dir=run_dir, savant=savant, snap=snap, repo_files=repo_files,
                  base_ref=base, agents=meta["agents"],
                  diff_provider=lambda: {k: diff_vs_base(v, base) for k, v in worktrees.items()},
                  mode=mode, effort=s.tower_effort, cache_key=f"ct-{meta['run_id']}-tower",
                  mailbox_dir=run_dir / "mailbox")
    tower.start()
    watcher = Watcher(log, worktrees, run_dir / "mailbox", started=meta.get("created"))
    watcher.start()
    alive = run_dir / "tower.alive"
    beating = threading.Event()

    def heartbeat() -> None:  # tells the dashboard this team's tower is running
        while not beating.wait(5.0):
            alive.write_text(str(os.getpid()), encoding="utf-8")

    alive.write_text(str(os.getpid()), encoding="utf-8")
    threading.Thread(target=heartbeat, name="heartbeat", daemon=True).start()

    def stop() -> None:
        beating.set()
        alive.unlink(missing_ok=True)
        watcher.stopping = True
        tower.stop()
        final = {k: diff_vs_base(v, base) for k, v in worktrees.items()}
        (run_dir / "final_diffs.json").write_text(json.dumps(final, indent=2), encoding="utf-8")
        log.append("tower", "run_finished", usage=ledger.summary())
    return stop, ledger


def launch_claude(worktree: Path, prompt: str, log_path: Path, test_command: str | None = None,
                  model: str | None = None) -> subprocess.Popen:
    """A headless Claude Code session (claude -p) working on one ticket. It may
    edit files in its own worktree and run git and the team's test command."""
    exe = shutil.which("claude")
    if not exe:
        raise SystemExit("Claude Code (`claude`) is not on PATH.")
    allowed = ["Bash(git add:*)", "Bash(git commit:*)", "Bash(git status:*)", "Bash(git diff:*)",
               "Bash(git log:*)"]
    if test_command:  # the test command itself (with extra arguments), not any program it starts with
        allowed += [f"Bash({test_command})", f"Bash({test_command}:*)"]
    cmd = [exe, "-p", prompt, "--permission-mode", "acceptEdits", "--max-turns", "60",
           "--allowedTools", *allowed]
    if model:
        cmd += ["--model", model]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    out = log_path.open("w", encoding="utf-8")
    return subprocess.Popen(cmd, cwd=str(worktree), stdout=out, stderr=subprocess.STDOUT)


def cmd_up(a) -> int:
    from .server import start_server
    run_dir, meta = find_team(a.team)
    mode = "watch" if (a.watch_only or meta.get("mode") == "watch") else "active"
    stop, ledger = start_tower(run_dir, meta, mode)
    port = free_port(a.port)
    start_server(port=port, run_dir=run_dir)
    url = f"http://localhost:{port}/?run={meta['run_id']}"
    print(f"Tower running for team {meta['run_id']} ({'watching only' if mode == 'watch' else 'active'}).")
    print(f"Dashboard: {url}")
    if not a.no_browser:
        _open_later(url, 1.0)
    procs = {}
    if a.launch:
        texts = meta.get("ticket_texts", {})
        missing = [x for x in meta["agents"] if not texts.get(x)]
        if missing:
            print(f"No ticket for {', '.join(missing)}: start those sessions yourself.")
        for agent, text in texts.items():
            prompt = (text + "\n\nWhen the ticket is done and the tests pass, commit your work with git "
                      "(git add -A, then git commit -m \"...\").")
            procs[agent] = launch_claude(Path(meta["worktrees"][agent]), prompt,
                                         run_dir / "agents" / f"{agent}.log", meta.get("test_command"),
                                         a.model)
            print(f"Started Claude Code for {agent} (log: {run_dir / 'agents' / f'{agent}.log'}).")
    else:
        print("Start one Claude Code session per agent (see `ct team new` output). Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
            if procs and all(p.poll() is not None for p in procs.values()) and a.exit_when_done:
                print("Every launched session has finished.")
                break
    except KeyboardInterrupt:
        pass
    stop()
    u = ledger.summary()
    print(f"Stopped. Tower usage: {u.get('calls', 0)} calls, ${u.get('run_list_cost_usd', 0):.3f} at list price.")
    print("Next: `ct merge` to merge the agents' branches and run your tests.")
    return 0


# -- ct merge -------------------------------------------------------------------

def cmd_merge(a) -> int:
    from .llm import Ledger, build_clients
    from .repo import commit_all, llm_resolver, merge_branches
    run_dir, meta = find_team(a.team)
    repo, team_id = Path(meta["repo_path"]), meta["run_id"]
    dirty = {agent: wt for agent, wt in meta["worktrees"].items()
             if Path(wt).exists() and _run(["git", "status", "--porcelain"], cwd=Path(wt)).stdout.strip()}
    if dirty and a.commit_wip:
        for agent, wt in dirty.items():
            commit_all(Path(wt), f"Agent {agent}: work in progress", author=f"Agent {agent}")
        print(f"Committed work in progress for {', '.join(dirty)}.")
    elif dirty:
        print(f"Uncommitted changes in {', '.join(dirty)} are left out (use --commit-wip to include them).")
    resolver = None
    if not a.no_resolve:
        s = settings()
        if s.api_key:
            _, worker, _ = build_clients(s, Ledger([CACHE / "usage.jsonl", run_dir / "usage.jsonl"]))
            resolver = llm_resolver(worker)
    branches = [(agent, f"ct/{team_id}/{agent}") for agent in meta["agents"]]
    dest = WORKTREES / team_id / "merged"
    result = merge_branches(repo, meta["base_ref"], branches, dest, f"ct/{team_id}/merged", resolver=resolver)
    test = a.test or meta.get("test_command")
    visible = None
    if test:
        proc = subprocess.run(test, cwd=str(dest), shell=True, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=3600)
        lines = (proc.stdout + proc.stderr).strip().splitlines()
        visible = {"exit_code": proc.returncode, "passed": proc.returncode == 0,
                   "tail": [l for l in lines if l.startswith(("FAILED", "ERROR"))][:100] + lines[-1:]}
    outcome = {"merged": result.merged, "merge_conflicts": result.conflicts,
               "merge_resolved": getattr(result, "resolved", {}), "merge_failed": getattr(result, "failed", []),
               "visible_tests": visible or {"exit_code": None, "passed": None, "tail": ["no test command"]},
               "probes": {}}
    summary_p = run_dir / "summary.json"
    summary = json.loads(summary_p.read_text(encoding="utf-8")) if summary_p.exists() else dict(meta)
    summary["outcome"] = outcome
    summary_p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if tower_running(run_dir):  # its process owns the log; the summary still updates the dashboard
        print("Note: the tower is still running for this team (`ct up`); stop it before merging next time.")
    else:
        from .events import EventLog
        EventLog(run_dir / "events.jsonl").append("tower", "outcome", **outcome)
    print(f"Merged {len(result.merged)} of {len(branches)} branches into ct/{team_id}/merged")
    print(f"  in {dest}")
    if result.conflicts:
        print(f"  text conflicts: {sum(len(v) for v in result.conflicts.values())} file(s), "
              f"{'resolved' if not outcome['merge_failed'] else 'some left unresolved: ' + ', '.join(outcome['merge_failed'])}")
    if visible:
        print(f"  tests ({test}): {'pass' if visible['passed'] else 'FAIL'}  {visible['tail'][-1] if visible['tail'] else ''}")
    print("\nNothing was merged into your own branches. To take the result:\n"
          f"  git merge ct/{team_id}/merged")
    return 0 if (visible is None or visible["passed"]) and not outcome["merge_failed"] else 1


# -- ct review ----------------------------------------------------------------

def cmd_review(a) -> int:
    from . import branch_review as br
    from .llm import Ledger, build_clients, list_cost
    repo = repo_root(a.repo)
    if not a.branches:
        raise SystemExit("Name the branches to check, e.g. `ct review main feature-a feature-b`.")
    data = br.collect(repo, a.base, a.branches, skip=tuple(a.skip or ()))
    est = br.token_estimate(data)
    nf, nb = len(data["repo_files"]), len(a.branches)
    print(f"Reading {nf} file{'s' * (nf != 1)} at {a.base} and {nb} branch diff{'s' * (nb != 1)}: "
          f"about {est:,} tokens in one request.", file=sys.stderr)
    if a.dry_run:
        return 0
    s = _need_key()
    out_dir = RUNS / f"review-{time.strftime('%Y%m%d-%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger([CACHE / "usage.jsonl", out_dir / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    savant, _, _ = build_clients(s, ledger)
    result = br.review(data, savant, effort=s.tower_effort)
    cost = list_cost(s.savant_model, result["prompt_tokens"], result["cached_tokens"], result["completion_tokens"])
    report = br.report_markdown(data, result, cost)
    br.save(out_dir, data, result, report)
    if a.out:
        Path(a.out).write_text(report, encoding="utf-8")
    if a.json:
        print(json.dumps({"branches": data["names"], **result}, indent=2, ensure_ascii=False))
    else:
        print(report)
    print(f"Saved to {out_dir} (`ct serve` shows it in the dashboard)", file=sys.stderr)
    return 3 if (a.fail_on_conflict and result["verified"]) else 0
