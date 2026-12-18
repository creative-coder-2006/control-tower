"""Runs a scenario: one worktree and one agent per ticket, the tower watching
(or not), then a merge, the visible test suite and the hidden probes."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .agents.worker import Worker
from .config import CACHE, ROOT, RUNS, WORKTREES, scrub, settings
from .events import EventLog
from .llm import Ledger, build_clients, estimate_tokens
from .review import INSTRUCTIONS
from .repo import (add_worktree, remove_worktree, diff_vs_base, head_sha, llm_resolver, merge_branches,
                   prepare_base_repo, render_snapshot, snapshot)
from .scenario import Scenario
from .tower import Tower



def new_run_id(scenario: Scenario, mode: str) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{scenario.name}-{mode}"


def run_scenario(scenario: Scenario, *, mode: str = "active", run_id: str | None = None,
                 agents: list[str] | None = None, max_steps: int | None = None,
                 serve: bool = False, port: int = 8765, time_limit: float = 4 * 3600) -> Path:
    assert mode in ("active", "watch", "off"), mode
    s = settings()
    if not s.api_key:
        raise SystemExit("SUBQ_API_KEY is not set (put it in .env)")
    run_id = run_id or new_run_id(scenario, mode)
    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger([CACHE / "usage.jsonl", run_dir / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    savant, worker_client, snap = build_clients(s, ledger)

    scenario.ensure_repo()
    prepare_base_repo(scenario.repo_path)
    base_ref = head_sha(scenario.repo_path, scenario.base_ref)
    repo_files = snapshot(scenario.repo_path, base_ref, skip_paths=tuple(scenario.snapshot_skip))
    chosen = [a for a in scenario.agents if not agents or a["id"] in agents]
    ids = [a["id"] for a in chosen]

    log = EventLog(run_dir / "events.jsonl")
    meta = {"run_id": run_id, "scenario": scenario.name, "title": scenario.title, "mode": mode,
            "base_ref": base_ref, "repo_url": scenario.repo_url, "agents": ids,
            "tickets": {a["id"]: a["title"] for a in chosen},
            "snapshot_skip": scenario.snapshot_skip,
            "repo_files": len(repo_files),
            "repo_tokens_est": estimate_tokens(render_snapshot(repo_files)),
            "planted_sha256": scenario.planted_hash(),
            "probes_sha256": scenario.probes_hash(),
            # which version of the tower's rules produced this run
            "review_instructions_sha256": hashlib.sha256(INSTRUCTIONS.encode("utf-8")).hexdigest(),
            "models": {"tower": s.savant_model, "worker": s.worker_model, "snap": s.snap_model}}
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.append("tower", "run_started", **{k: meta[k] for k in
                                           ("scenario", "title", "mode", "base_ref", "agents", "tickets",
                                            "repo_files", "repo_tokens_est")})

    server = None
    if serve:
        from .server import start_server
        server = start_server(port=port, run_dir=run_dir)
        print(f"Dashboard: http://localhost:{port}/?run={run_id}")

    worktrees = {}
    for a in ids:
        wt = WORKTREES / run_id / a
        add_worktree(scenario.repo_path, wt, f"ct/{run_id}/{a}", base_ref)
        worktrees[a] = wt

    base_tests = preflight(scenario, worktrees[ids[0]])
    meta["base_tests"] = base_tests
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.append("tower", "note", text=f"base test suite before any change: {(base_tests['tail'] or ['?'])[-1]}")
    if not base_tests["passed"]:
        raise SystemExit("The scenario's base fails its own test suite; fix the scenario first:\n"
                         + "\n".join(base_tests["tail"]))

    def diff_provider() -> dict[str, str]:
        return {a: diff_vs_base(wt, base_ref) for a, wt in worktrees.items()}

    tower = None
    if mode in ("active", "watch"):
        tower = Tower(log=log, run_dir=run_dir, savant=savant, snap=snap, repo_files=repo_files,
                      base_ref=base_ref, agents=ids, diff_provider=diff_provider, mode=mode,
                      effort=s.tower_effort, cache_key=f"ct-{run_id}-tower")
        tower.start()

    test_cmd = scenario.fill(scenario.test_command)
    workers = [Worker(agent=a["id"], ticket=a, kickoff=scenario.kickoff, repo_name=scenario.title,
                      team_size=len(ids), worktree=worktrees[a["id"]], base_ref=base_ref,
                      base_files=repo_files, log=log, client=worker_client, test_command=test_cmd,
                      tower=tower if mode == "active" else None,
                      followups=a.get("followups", []), max_steps=max_steps or scenario.max_steps,
                      effort=s.worker_effort, cache_key=f"ct-{run_id}-{a['id']}")
               for a in chosen]
    t0 = time.time()
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=max(1.0, time_limit - (time.time() - t0)))
    if tower is not None:
        # one last look once everyone is done (watch mode shows what it would have caught)
        if mode == "watch":
            tower.review(reason="final")
        tower.stop()

    final_diffs = diff_provider()
    (run_dir / "final_diffs.json").write_text(json.dumps(final_diffs, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
    outcome = evaluate(scenario, run_id, base_ref, ids, resolver=llm_resolver(worker_client))
    log.append("tower", "outcome", **outcome)
    summary = {**meta, "outcome": outcome, "usage": ledger.summary(),
               "wall_s": round(time.time() - t0, 1),
               "agents_status": {w.agent: {"status": w.status, "steps": w.step, "done": w.done,
                                           "error": w.error} for w in workers},
               "tower": tower.summary() if tower else None}
    (run_dir / "summary.json").write_text(json.dumps(scrub(summary), indent=2, ensure_ascii=False, default=str),
                                          encoding="utf-8")
    log.append("tower", "run_finished", wall_s=summary["wall_s"], usage=summary["usage"])
    if server is not None:
        print("Run finished; the dashboard keeps serving. Ctrl+C to stop.")
    return run_dir


def test_env() -> dict:
    return dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")


def run_visible(scenario: Scenario, path: Path) -> dict:
    """The scenario's visible test suite in one checkout, with every failing
    test's name kept (not just the last few lines)."""
    try:
        vis = subprocess.run(scenario.fill(scenario.visible_tests), cwd=str(path), capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=1800, env=test_env())
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "passed": False, "tail": ["timed out"]}
    lines = (vis.stdout + vis.stderr).strip().splitlines()
    named = [l for l in lines if l.startswith(("FAILED", "ERROR"))][:100]
    tail = named + lines[-1:] if named else lines[-3:]
    return {"exit_code": vis.returncode, "passed": vis.returncode == 0, "tail": tail}


def preflight(scenario: Scenario, path: Path | None = None) -> dict:
    """Run the visible suite on the untouched base before any agent starts: a
    scenario whose base is already red would make every outcome meaningless."""
    if path is not None:
        return run_visible(scenario, path)
    scenario.ensure_repo()
    wt = WORKTREES / f"preflight-{scenario.name}"
    remove_worktree(scenario.repo_path, wt)
    add_worktree(scenario.repo_path, wt, f"ct/preflight-{scenario.name}", scenario.base_ref)
    try:
        return run_visible(scenario, wt)
    finally:
        remove_worktree(scenario.repo_path, wt)


def evaluate(scenario: Scenario, run_id: str, base_ref: str, agents: list[str],
             resolver=None) -> dict:
    """Merge every agent branch (textual conflicts resolved the same way in
    every mode), run the visible suite, then the hidden probes."""
    dest = WORKTREES / run_id / "merged"
    merge = merge_branches(scenario.repo_path, base_ref,
                           [(a, f"ct/{run_id}/{a}") for a in agents], dest, f"ct/{run_id}/merged",
                           resolver=resolver)
    env = test_env()
    visible = run_visible(scenario, dest)
    probes = run_probes(scenario, dest, env)
    return {"merged": merge.merged, "merge_conflicts": merge.conflicts,
            "merge_resolved": merge.resolved, "merge_failed": merge.failed,
            "visible_tests": visible, "probes": probes}


def run_probes(scenario: Scenario, worktree: Path, env: dict) -> dict:
    src = scenario.dir / scenario.probes_dir
    if not src.exists():
        return {}
    target = worktree / "tests" / "ct_probes"
    shutil.copytree(src, target, dirs_exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        xml_path = Path(tmp) / "probes.xml"
        cmd = [scenario.python, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               "tests/ct_probes", f"--junitxml={xml_path}"]
        subprocess.run(cmd, cwd=str(worktree), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900, env=env)
        results = {}
        if xml_path.exists():
            for case in ET.parse(xml_path).getroot().iter("testcase"):
                bad = case.find("failure") if case.find("failure") is not None else case.find("error")
                status = ("skipped" if case.find("skipped") is not None
                          else "failed" if bad is not None else "passed")
                results[case.get("name")] = {
                    "status": status,
                    "message": (bad.get("message") or "")[:400] if bad is not None else ""}
    shutil.rmtree(target, ignore_errors=True)
    by_conflict = {}
    for c in scenario.planted().get("conflicts", []):
        probe = c.get("probe")
        hits = {name: r for name, r in results.items() if probe and name.startswith(probe)}
        by_conflict[c["id"]] = ("passed" if hits and all(r["status"] == "passed" for r in hits.values())
                                else "failed" if hits else "missing")
    return {"tests": results, "by_conflict": by_conflict,
            "passed": sum(v == "passed" for v in by_conflict.values()),
            "total": len(by_conflict)}
