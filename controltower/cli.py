"""Command line: python -m controltower <command> (or python ct.py <command>)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .config import CACHE, ROOT, RUNS, WORKTREES, settings



def cmd_run(a) -> int:
    from .runner import run_scenario
    from .scenario import load
    sc = load(a.scenario)
    agents = a.agents.split(",") if a.agents else None
    run_dir = run_scenario(sc, mode=a.mode, run_id=a.run_id, agents=agents, max_steps=a.max_steps,
                           serve=a.serve, port=a.port)
    print(f"Run saved to {run_dir}")
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    o = summary["outcome"]
    print(f"merged: {o['merged']}  merge conflicts: {o['merge_conflicts']}  "
          f"visible tests pass: {o['visible_tests']['passed']}  "
          f"probes: {o['probes'].get('passed')}/{o['probes'].get('total')}")
    if a.serve:
        _wait_forever()
    return 0


def cmd_evaluate(a) -> int:
    """Re-run the merge, visible tests and hidden probes for a finished run."""
    from .events import EventLog
    from .llm import Ledger, build_clients
    from .runner import evaluate
    from .scenario import load
    run_dir = RUNS / a.run
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    sc = load(meta["scenario"])
    s = settings()
    ledger = Ledger([CACHE / "usage.jsonl", run_dir / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    _, worker, _ = build_clients(s, ledger)
    from .repo import llm_resolver
    sc.ensure_repo()
    outcome = evaluate(sc, a.run, meta["base_ref"], meta["agents"], resolver=llm_resolver(worker))
    log = EventLog(run_dir / "events.jsonl")
    log.append("tower", "outcome", re_evaluated=True, **outcome)
    sp = run_dir / "summary.json"
    if sp.exists():
        summary = json.loads(sp.read_text(encoding="utf-8"))
        summary["outcome"] = outcome
    else:  # the run stopped before writing its summary (e.g. the merge failed)
        evs = log.snapshot()
        agent_evs = [e for e in evs if e.get("agent") != "tower"]
        summary = {**meta, "outcome": outcome,
                   "wall_s": round(agent_evs[-1]["t"], 1) if agent_evs else None,
                   "usage": _usage_totals(run_dir / "usage.jsonl"),
                   "agents_status": {a_: {"steps": max([e.get("step", 0) for e in evs if e.get("agent") == a_] or [0]),
                                          "done": any(e.get("kind") == "finish" and e.get("agent") == a_ for e in evs)}
                                     for a_ in meta["agents"]}}
        if not any(e.get("kind") == "run_finished" for e in evs):
            log.append("tower", "run_finished", wall_s=summary["wall_s"], usage=summary["usage"])
    from .config import scrub
    sp.write_text(json.dumps(scrub(summary), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    p = outcome["probes"]
    print(json.dumps({"merged": outcome["merged"], "textual_conflicts": outcome["merge_conflicts"],
                      "resolved": outcome["merge_resolved"], "failed": outcome["merge_failed"],
                      "visible_tests_pass": outcome["visible_tests"]["passed"],
                      "probes": f"{p.get('passed')}/{p.get('total')}", "by_conflict": p.get("by_conflict")},
                     indent=1))
    return 0


def _usage_totals(path: Path) -> dict:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []
    return {"calls": len(rows),
            "run_list_cost_usd": round(sum(r.get("list_cost_usd", 0) for r in rows), 4),
            "prompt": sum(r.get("prompt_tokens", 0) for r in rows),
            "cached": sum(r.get("cached_tokens", 0) for r in rows),
            "completion": sum(r.get("completion_tokens", 0) for r in rows)}


def cmd_serve(a) -> int:
    from .product import _open_later, free_port
    from .server import start_server
    run_dir = RUNS / a.run if a.run else None
    port = free_port(a.port)
    url = f"http://localhost:{port}/" + (f"?run={a.run}" if a.run else "")
    print(f"Dashboard: {url}  (Ctrl+C to stop)")
    if not getattr(a, "no_browser", True):
        _open_later(url, 1.0)
    start_server(port=port, run_dir=run_dir, block=True)
    return 0


def cmd_seal(a) -> int:
    from .bench.run import seal
    from .scenario import load
    info = seal(load(a.scenario))
    print(f"Sealed {info['conflicts']} planted conflicts, sha256 {info['sha256']}. "
          "Commit scenarios/<name>/PREREGISTRATION.md before running the benchmark.")
    return 0


def cmd_bench(a) -> int:
    from .bench.run import run_bench
    dirs = [Path(r) if Path(r).exists() else RUNS / r for r in a.runs]
    out = run_bench(dirs, a.conditions.split(","), repeats=a.repeats, concurrency=a.concurrency,
                    out=Path(a.into) if a.into else None)
    if a.into:  # merge with what the folder already held
        from .bench.run import rescore
        rescore(out)
    print((out / "RESULTS.md").read_text(encoding="utf-8"))
    print(f"Receipts in {out}")
    return 0


def cmd_pair(a) -> int:
    """Record one scenario with the tower off and with it on, side by side, so
    both runs see the same conditions. The second run starts only once the
    first has passed its preflight and made its worktrees, so the two never
    touch the base clone at the same moment."""
    import subprocess
    from .scenario import load
    load(a.scenario).ensure_repo()  # the team branch, once, before either run

    def start(mode: str, run_id: str):
        return subprocess.Popen([sys.executable, "-u", str(ROOT / "ct.py"), "run", a.scenario,
                                 "--mode", mode, "--run-id", run_id])

    first = start("off", a.off_id)
    meta_path = RUNS / a.off_id / "meta.json"
    base, t0 = None, time.time()
    while first.poll() is None and time.time() - t0 < 1800:
        try:
            base = json.loads(meta_path.read_text(encoding="utf-8")).get("base_tests")
        except (OSError, ValueError):
            base = None
        if base is not None:
            break
        time.sleep(3)
    if base is None or not base.get("passed"):
        code = first.wait()
        print(f"[pair] {a.off_id} stopped before its agents started (exit {code}); "
              f"{a.on_id} was not started")
        return code or 1
    second = start("active", a.on_id)
    codes = {a.off_id: first.wait(), a.on_id: second.wait()}
    print(f"[pair] exit codes: {codes}")
    return max(codes.values())


def cmd_preflight(a) -> int:
    """Run a scenario's visible test suite on its untouched base."""
    from .runner import preflight
    from .scenario import load
    res = preflight(load(a.scenario))
    print("\n".join(res["tail"]))
    print("base is green" if res["passed"] else "base FAILS its own tests")
    return 0 if res["passed"] else 1


def cmd_rescore(a) -> int:
    from .bench.run import rescore
    out = rescore(Path(a.results))
    print((out / "RESULTS.md").read_text(encoding="utf-8"))
    return 0


def cmd_review(a) -> int:
    """One-off review of a recorded run under one condition (handy for checks)."""
    from .bench.conditions import CONDITIONS, load_recorded
    from .llm import Ledger, build_clients
    from .review import RESPONSE_FORMAT, parse_review
    from .verify import Sources, verify_review
    rd = Path(a.run) if Path(a.run).exists() else RUNS / a.run
    rec = load_recorded(rd)
    s = settings()
    ledger = Ledger([CACHE / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    savant, _, _ = build_clients(s, ledger)
    src = Sources.build(rec.events, rec.diffs, rec.repo_files)
    for req in CONDITIONS[a.condition](rec):
        print(f"--- {req.label}: ~{req.tokens:,} tokens")
        res = savant.complete(req.messages, response_format=RESPONSE_FORMAT, effort=s.tower_effort,
                              max_tokens=64_000, label=f"review:{req.label}")
        verified, rejected = verify_review(parse_review(res.content), src)
        print(f"    {res.prompt_tokens:,} prompt tokens ({res.cached_tokens:,} cached), {res.latency}s")
        for v in verified:
            print(f"    VERIFIED [{v['kind']}] {v['title']} ({', '.join(v['agents'])})")
        for r in rejected:
            print(f"    rejected [{r['kind']}] {r['title']}: {r['reject_reason']}")
    return 0


def cmd_claude_setup(a) -> int:
    """Old name for `ct team new --repo ... --names ...`."""
    from .product import cmd_team_new
    a.names, a.tickets, a.test, a.id, a.base, a.agents, a.skip = a.agents, None, None, a.run, a.ref, 0, None
    return cmd_team_new(a)


def cmd_watch(a) -> int:
    """Old name for `ct up --team ...` (without opening a browser unless --serve)."""
    from .product import cmd_up
    a.team, a.watch_only, a.no_browser, a.launch, a.exit_when_done, a.model = (
        a.run, a.mode == "watch", not a.serve, False, False, None)
    return cmd_up(a)


def cmd_hook(a) -> int:
    """Claude Code runs this. Bytes in and out are UTF-8 whatever the console
    code page is: a title with an arrow in it must not crash the gate (a crash
    exits 1, which lets the commit through)."""
    from .adapters.claude_code import hook_post, hook_pre
    if a.kind == "pre":
        stdin = sys.stdin.buffer.read().decode("utf-8", "replace")
        code, msg = hook_pre(Path(a.run), a.agent, stdin, timeout=a.timeout)
        if code:
            sys.stderr.buffer.write((msg + "\n").encode("utf-8"))
            sys.stderr.flush()
        return code
    out = hook_post(Path(a.run), a.agent)
    if out:
        sys.stdout.buffer.write((out + "\n").encode("utf-8"))
        sys.stdout.flush()
    return 0


def cmd_scrub(a) -> int:
    """Remove local absolute paths from recorded runs and benchmark receipts."""
    from .config import scrub
    roots = [Path(p) for p in a.paths] or [RUNS, ROOT / "bench" / "results"]
    changed = 0
    for root in roots:
        for p in root.rglob("*") if root.is_dir() else [root]:
            if p.suffix not in (".json", ".jsonl", ".md") or not p.is_file():
                continue
            text = p.read_text(encoding="utf-8")
            if scrub(text) == text:  # no local paths in this file (raw or JSON-escaped)
                continue
            if p.suffix == ".jsonl":
                lines = [json.dumps(scrub(json.loads(l)), ensure_ascii=False) if l.strip() else l
                         for l in text.splitlines()]
                new = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
            elif p.suffix == ".json":
                new = json.dumps(scrub(json.loads(text)), indent=2, ensure_ascii=False)
            else:
                new = scrub(text)
            p.write_text(new, encoding="utf-8")
            changed += 1
    print(f"scrubbed {changed} files")
    return 0


def cmd_smoke(a) -> int:
    """Two tiny calls to check the key, Savant and Snap."""
    from .llm import Ledger, build_clients
    s = settings()
    if not s.api_key:
        print("SUBQ_API_KEY is not set (put it in .env)")
        return 1
    savant, _, snap = build_clients(s, Ledger([CACHE / "usage.jsonl"]))
    t = time.time()
    ans = snap.decide("The sky is blue.", {"q": {"type": "noul", "instructions": "Is the sky blue?"}})
    print(f"Snap ok in {time.time() - t:.1f}s: p(yes)={ans['q']['noul']:.3f}")
    t = time.time()
    res = savant.complete([{"role": "user", "content": "Reply with exactly: ready"}], effort="low")
    print(f"Savant ok in {time.time() - t:.1f}s: {res.content.strip()!r}")
    return 0


def cmd_usage(a) -> int:
    p = CACHE / "usage.jsonl"
    if not p.exists():
        print("No API calls yet.")
        return 0
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    total = sum(r.get("list_cost_usd", 0) for r in rows)
    prompt = sum(r.get("prompt_tokens", 0) for r in rows)
    cached = sum(r.get("cached_tokens", 0) for r in rows)
    print(f"{len(rows)} calls, {prompt:,} prompt tokens ({cached:,} cached), list price ${total:.2f}")
    return 0


def _wait_forever() -> None:
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


HELP = """\
Control Tower: a live tech lead for parallel coding agents.

Get started
  init          save your SubQ API key and check it works
  doctor        check your setup (git, key, Claude Code, ...)
  demo          watch two agents collide and the tower fix it

A team of Claude Code agents
  team new      one git worktree per agent, with the tower's hooks
  team list     your teams
  up            start the tower and open the dashboard
  merge         merge the team's branches and run your tests

Any branches (Cursor, Codex, people, ...)
  review        check branches against each other in one request

Dashboard
  serve         open the dashboard for live or recorded runs

Research (from a source checkout)
  run, pair, bench, seal, preflight, rescore, evaluate, review-run,
  usage, smoke, scrub

Run `ct <command> -h` for a command's options."""


def main(argv: list[str] | None = None) -> int:
    from . import product as P
    p = argparse.ArgumentParser(prog="ct", usage="ct <command> [options]", description=HELP,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"control-tower {_version()}")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    i = sub.add_parser("init", help="save your SubQ API key")
    i.add_argument("--api-key-stdin", action="store_true", help="read the key from standard input")
    i.add_argument("--prompt", action="store_true", help="ask for the key even if SUBQ_API_KEY is set")
    i.add_argument("--no-check", action="store_true", help="save without testing the key")
    i.set_defaults(fn=P.cmd_init)

    d = sub.add_parser("doctor", help="check your setup")
    d.add_argument("--online", action="store_true", help="also make two tiny API calls")
    d.set_defaults(fn=P.cmd_doctor)

    dm = sub.add_parser("demo", help="two agents collide on a toy app; watch the tower fix it")
    dm.add_argument("--port", type=int, default=8765)
    dm.add_argument("--mode", choices=["active", "watch", "off"], default="active")
    dm.add_argument("--no-browser", action="store_true")
    dm.add_argument("--exit", action="store_true", help="exit when the run ends instead of keeping the dashboard up")
    dm.set_defaults(fn=P.cmd_demo)

    t = sub.add_parser("team", help="create and list teams of Claude Code agents")
    tsub = t.add_subparsers(dest="team_cmd", metavar="<new|list>")
    tn = tsub.add_parser("new", help="one worktree per agent, with the tower's hooks")
    tn.add_argument("--agents", type=int, default=2, help="how many agents (named A, B, ...)")
    tn.add_argument("--names", help="agent names instead, e.g. api,web,docs")
    tn.add_argument("--tickets", help="markdown file with one '## <agent>: <title>' section per agent")
    tn.add_argument("--base", default="HEAD", help="where the agents start (default: HEAD)")
    tn.add_argument("--test", help="your test command, used by `ct merge` (e.g. \"pytest -q\")")
    tn.add_argument("--repo", help="the repository (default: the one you're in)")
    tn.add_argument("--id", help="team name (default: <repo>-<date>-<time>)")
    tn.add_argument("--mode", choices=["active", "watch"], default="active",
                    help="watch: report only, never message agents or block commits")
    tn.add_argument("--skip", action="append",
                    help="leave a path prefix out of what the tower reads (repeatable), e.g. vendor/")
    tn.set_defaults(fn=P.cmd_team_new)
    tl = tsub.add_parser("list", help="your teams")
    tl.set_defaults(fn=P.cmd_team_list)
    t.set_defaults(fn=lambda a: (t.print_help(), 0)[1])

    up = sub.add_parser("up", help="start the tower and the dashboard for a team")
    up.add_argument("--team", help="team name (default: the newest for this repository)")
    up.add_argument("--port", type=int, default=8765)
    up.add_argument("--watch-only", action="store_true", help="report only: no messages, no commit gate")
    up.add_argument("--no-browser", action="store_true")
    up.add_argument("--launch", action="store_true",
                    help="also start a headless Claude Code session per agent with a ticket")
    up.add_argument("--model", help="model for --launch sessions (e.g. sonnet)")
    up.add_argument("--exit-when-done", action="store_true", help="with --launch: stop when every session ends")
    up.set_defaults(fn=P.cmd_up)

    m = sub.add_parser("merge", help="merge the team's branches and run your tests")
    m.add_argument("--team")
    m.add_argument("--test", help="test command to run on the merged code")
    m.add_argument("--commit-wip", action="store_true", help="commit agents' uncommitted work first")
    m.add_argument("--no-resolve", action="store_true", help="don't let Savant resolve text conflicts")
    m.set_defaults(fn=P.cmd_merge)

    rv = sub.add_parser("review", help="check branches against each other in one request")
    rv.add_argument("base", help="the branch they started from, e.g. main")
    rv.add_argument("branches", nargs="*", help="the branches to check")
    rv.add_argument("--repo")
    rv.add_argument("--skip", action="append", help="leave a path prefix out (repeatable), e.g. vendor/")
    rv.add_argument("--out", help="also write the report to this file")
    rv.add_argument("--json", action="store_true", help="print JSON instead of the report")
    rv.add_argument("--dry-run", action="store_true", help="only show how big the request would be")
    rv.add_argument("--fail-on-conflict", action="store_true", help="exit with status 3 if conflicts are found")
    rv.set_defaults(fn=P.cmd_review)

    sv = sub.add_parser("serve", help="dashboard for live or recorded runs")
    sv.add_argument("--run")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(fn=cmd_serve)

    r = sub.add_parser("run", help="(research) run a scenario with built-in agents")
    r.add_argument("scenario")
    r.add_argument("--mode", choices=["active", "watch", "off"], default="active")
    r.add_argument("--agents", help="comma-separated subset, e.g. A,B")
    r.add_argument("--max-steps", type=int)
    r.add_argument("--run-id")
    r.add_argument("--serve", action="store_true")
    r.add_argument("--port", type=int, default=8765)
    r.set_defaults(fn=cmd_run)

    ev = sub.add_parser("evaluate", help="(research) re-run merge, visible tests and probes")
    ev.add_argument("run")
    ev.set_defaults(fn=cmd_evaluate)

    se = sub.add_parser("seal", help="(research) pre-register a scenario's planted conflicts")
    se.add_argument("scenario")
    se.set_defaults(fn=cmd_seal)

    b = sub.add_parser("bench", help="(research) split test on recorded runs")
    b.add_argument("runs", nargs="+")
    b.add_argument("--conditions", default="full,search_agent,per_agent")
    b.add_argument("--repeats", type=int, default=3)
    b.add_argument("--concurrency", type=int, default=6)
    b.add_argument("--into", help="append to an existing bench/results/<id> folder")
    b.set_defaults(fn=cmd_bench)

    pr = sub.add_parser("pair", help="(research) record a scenario with the tower off and on")
    pr.add_argument("scenario")
    pr.add_argument("--off-id", required=True)
    pr.add_argument("--on-id", required=True)
    pr.set_defaults(fn=cmd_pair)

    pf = sub.add_parser("preflight", help="(research) a scenario's visible tests on its base")
    pf.add_argument("scenario")
    pf.set_defaults(fn=cmd_preflight)

    rs = sub.add_parser("rescore", help="(research) re-score a benchmark from its raw outputs")
    rs.add_argument("results", help="a bench/results/<id> directory")
    rs.set_defaults(fn=cmd_rescore)

    rr = sub.add_parser("review-run", help="(research) one review of a recorded run")
    rr.add_argument("run")
    rr.add_argument("--condition", default="full")
    rr.set_defaults(fn=cmd_review)

    cs = sub.add_parser("claude-setup", help="(old name for `team new`)")
    cs.add_argument("--repo", required=True)
    cs.add_argument("--agents", default="A,B")
    cs.add_argument("--ref", default="HEAD")
    cs.add_argument("--run")
    cs.add_argument("--mode", choices=["active", "watch"], default="active")
    cs.set_defaults(fn=cmd_claude_setup)

    w = sub.add_parser("watch", help="(old name for `up`)")
    w.add_argument("--run", required=True)
    w.add_argument("--mode", choices=["active", "watch"], default="active")
    w.add_argument("--serve", action="store_true")
    w.add_argument("--port", type=int, default=8765)
    w.set_defaults(fn=cmd_watch)

    h = sub.add_parser("hook", help="(called by Claude Code hooks)")
    h.add_argument("kind", choices=["pre", "post"])
    h.add_argument("--run", required=True)
    h.add_argument("--agent", required=True)
    h.add_argument("--timeout", type=float, default=900)
    h.set_defaults(fn=cmd_hook)

    sc_ = sub.add_parser("scrub", help="(research) remove local paths from recorded runs")
    sc_.add_argument("paths", nargs="*")
    sc_.set_defaults(fn=cmd_scrub)

    sm = sub.add_parser("smoke", help="(research) check the API key with Savant and Snap")
    sm.set_defaults(fn=cmd_smoke)

    u = sub.add_parser("usage", help="(research) tokens and list-price cost so far")
    u.set_defaults(fn=cmd_usage)

    for stream in (sys.stdout, sys.stderr):  # reports go to files and pipes as UTF-8
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    a = p.parse_args(argv)
    if not getattr(a, "fn", None):
        p.print_help()
        return 0
    return a.fn(a)


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("control-tower")
    except Exception:  # noqa: BLE001 - not installed: a source checkout
        return "1.0.0 (source checkout)"
