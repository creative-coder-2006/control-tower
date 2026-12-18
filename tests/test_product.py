"""The everyday commands (ct init, doctor, team, up, merge, review), with no API
calls: fake clients stand in for SubQ, and every subprocess points at an
address where nothing listens."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from controltower import branch_review as br
from controltower import config, product, server
from controltower.adapters import claude_code as cc
from controltower.llm import ChatResult

ROOT = Path(__file__).resolve().parent.parent

ISO_APP = 'def created_at():\n    # store as ISO-8601 UTC string\n    return now().strftime("%Y-%m-%dT%H:%M:%SZ")\n'
EPOCH_EXPORT = ('def changed_since(rows, since_ms):\n    # updated_at is epoch milliseconds\n'
                '    return [r for r in rows if r["updated_at"] > since_ms]\n')

REVIEW = {
    "conflicts": [
        {"key": "updated-at-format", "kind": "format_mismatch", "severity": "high",
         "title": "created_at stored as ISO text but compared as epoch ms",
         "agents": ["A", "B"],
         "evidence": [
             {"ref": "A:app.py:3", "quote": 'now().strftime("%Y-%m-%dT%H:%M:%SZ")'},
             {"ref": "B:export.py:3", "quote": 'r["updated_at"] > since_ms'}],
         "why_tests_miss_it": "each side tests its own data",
         "resolution": "Use ISO-8601 UTC strings everywhere (README rule).",
         "messages": [{"to": "B", "text": "Parse updated_at as ISO-8601 UTC, not epoch ms."}]},
        {"key": "made-up", "kind": "contract_mismatch", "severity": "low", "title": "invented",
         "agents": ["A", "B"], "evidence": [{"ref": "A:app.py:1", "quote": "nothing like this exists"}],
         "why_tests_miss_it": "", "resolution": "", "messages": [{"to": "A", "text": "x"}]},
    ],
    "resolved_keys": [], "notes": ""}


class FakeSavant:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def complete(self, messages, **kw):
        self.calls.append(kw)
        return ChatResult(content=json.dumps(self.payload),
                          usage={"prompt_tokens": 1000, "completion_tokens": 50,
                                 "prompt_tokens_details": {"cached_tokens": 600}})


def git(args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout


def ct(args, home, cwd=None, stdin=None, env=None):
    """`ct` as a user runs it, with its data in `home` and no way to reach the API."""
    e = dict(os.environ, CT_HOME=str(home), SUBQ_API_KEY="", PYTHONIOENCODING="utf-8",
             SUBQ_BASE_URL="http://127.0.0.1:9/v1")
    e.update(env or {})
    return subprocess.run([sys.executable, str(ROOT / "ct.py"), *args], cwd=str(cwd or Path(home).parent), env=e,
                          input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=120)


@pytest.fixture
def repo(tiny_repo):
    return tiny_repo


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """In-process commands keep their data in tmp_path and never read a real key."""
    home = tmp_path / "home"
    for mod in (product, config, server):
        monkeypatch.setattr(mod, "RUNS", home / "runs", raising=False)
        monkeypatch.setattr(mod, "WORKTREES", home / "worktrees", raising=False)
        monkeypatch.setattr(mod, "CACHE", home / "cache", raising=False)
    monkeypatch.setattr(config, "CONFIG_FILE", home / "config.json")
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(config, "_from_dotenv", {})
    monkeypatch.setenv("SUBQ_API_KEY", "test-key-not-real")
    monkeypatch.setenv("SUBQ_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(cc, "PROJECTS", tmp_path / "claude-projects")
    return home


# -- help, init, doctor ---------------------------------------------------------

def test_help_groups_the_everyday_commands(tmp_path):
    for args in ([], ["--help"]):
        out = ct(args, tmp_path)
        assert out.returncode == 0, out.stderr
        assert "team new" in out.stdout and "review" in out.stdout and "Research" in out.stdout


def test_init_saves_key_outside_repo_and_doctor_finds_it(tmp_path):
    home = tmp_path / "home"
    assert "no SubQ API key" in ct(["doctor"], home).stdout
    out = ct(["init", "--api-key-stdin", "--no-check"], home, stdin="sk-test-not-real\n")
    assert out.returncode == 0, out.stderr
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["api_key"] == "sk-test-not-real"
    if os.name == "posix":
        assert (home / "config.json").stat().st_mode & 0o077 == 0
    doc = ct(["doctor"], home)
    assert doc.returncode == 0, doc.stdout
    assert "SubQ API key found" in doc.stdout and str(home / "config.json") in doc.stdout
    assert "sk-test-not-real" not in doc.stdout + doc.stderr  # never printed
    assert ct(["init", "--api-key-stdin", "--no-check"], home, stdin="\n").returncode == 1


def test_key_precedence_env_over_config(isolated, monkeypatch):
    config.save_config({"api_key": "from-config"})
    assert config.settings().api_key == "test-key-not-real"
    monkeypatch.setenv("SUBQ_API_KEY", "")
    assert config.settings().api_key == "from-config"
    assert config.api_key_source() == str(config.CONFIG_FILE)


def test_launcher_switches_to_module_when_installed(monkeypatch):
    assert "ct.py" in config.launcher()
    monkeypatch.setattr(config, "SOURCE_CHECKOUT", False)
    assert config.launcher().endswith("-m controltower")


def test_builtin_demo_scenario_keeps_its_sealed_hash():
    from controltower.scenario import load
    sc = load("shakeout")
    sealed = (sc.dir / "PREREGISTRATION.md").read_text(encoding="utf-8")
    assert sc.planted_hash() in sealed and sc.dir.parent.name == "builtin"


# -- teams ------------------------------------------------------------------------

def test_parse_tickets_markdown_and_json(tmp_path):
    md = tmp_path / "t.md"
    md.write_text("# Sprint\n\n## api: Add /export\nReturn rows changed since a time.\n\n"
                  "## web: Show the export button\nCall the API.\n", encoding="utf-8")
    t = product.parse_tickets(md)
    assert list(t) == ["api", "web"] and t["api"]["title"] == "Add /export"
    assert t["web"]["text"] == "Call the API."
    js = tmp_path / "t.json"
    js.write_text(json.dumps({"A": "Store timestamps\nas ISO", "B": "Export"}), encoding="utf-8")
    assert product.parse_tickets(js)["A"]["title"] == "Store timestamps"


def test_team_new_makes_worktrees_with_hooks(tmp_path, repo):
    home = tmp_path / "home"
    tickets = tmp_path / "tickets.md"
    tickets.write_text("## A: Timestamps\nStore created_at.\n\n## B: Export\nExport rows.\n", encoding="utf-8")
    out = ct(["team", "new", "--tickets", str(tickets), "--test", "python -c pass", "--id", "t1"], home, cwd=repo)
    assert out.returncode == 0, out.stderr
    meta = json.loads((home / "runs" / "t1" / "meta.json").read_text(encoding="utf-8"))
    assert meta["agents"] == ["A", "B"] and meta["tickets"] == {"A": "Timestamps", "B": "Export"}
    assert meta["test_command"] == "python -c pass"
    wt = Path(meta["worktrees"]["A"])
    assert wt == home / "worktrees" / "t1" / "A" and (wt / "app.py").exists()
    assert "ct/t1/A" in git(["branch", "--list", "ct/t1/*"], repo)
    hooks = json.loads((wt / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["hooks"]
    pre = hooks["PreToolUse"][0]["hooks"][0]["command"]
    assert " hook pre " in pre and "--agent A" in pre and str(home / "runs" / "t1") in pre
    assert git(["status", "--porcelain"], wt) == ""  # the hooks file never shows up as a change
    assert f'cd "{wt}"' in out.stdout
    listed = ct(["team", "list"], home)
    assert "t1" in listed.stdout and "2 agents" in listed.stdout
    again = ct(["team", "new", "--agents", "2", "--id", "t1"], home, cwd=repo)
    assert again.returncode != 0 and "already exists" in again.stderr


def test_team_new_outside_a_repo_explains(tmp_path):
    out = ct(["team", "new"], tmp_path / "home", cwd=tmp_path)
    assert out.returncode != 0 and "not inside a git repository" in out.stderr


def test_hooks_keep_the_repos_own_local_settings(tmp_path):
    wt = tmp_path / "wt"
    (wt / ".claude").mkdir(parents=True)
    old = {"permissions": {"allow": ["Bash(npm test)"]},
           "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "lint"}]},
                                    {"matcher": "Bash", "hooks": [{"type": "command",
                                                                   "command": "py ct.py hook pre --run x --agent A"}]}]}}
    (wt / ".claude" / "settings.local.json").write_text(json.dumps(old), encoding="utf-8")
    cc.install_hooks(wt, tmp_path / "run", "A")
    new = json.loads((wt / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    assert new["permissions"] == old["permissions"]
    pre = new["hooks"]["PreToolUse"]
    assert [e["matcher"] for e in pre] == ["Edit", "Bash"]  # user's hook kept, old tower hook replaced
    assert str(tmp_path / "run") in pre[1]["hooks"][0]["command"]


# -- ct review ------------------------------------------------------------------

def _two_branches(repo):
    base = git(["rev-parse", "HEAD"], repo).strip()
    git(["checkout", "-q", "-b", "fa"], repo)
    (repo / "app.py").write_text(ISO_APP, encoding="utf-8")
    git(["commit", "-q", "-am", "Store created_at as an ISO-8601 UTC string"], repo)
    git(["checkout", "-q", base], repo)
    git(["checkout", "-q", "-b", "fb"], repo)
    (repo / "export.py").write_text(EPOCH_EXPORT, encoding="utf-8")
    git(["add", "-A"], repo)
    git(["commit", "-q", "-m", "Export rows changed since a time (epoch ms)"], repo)
    git(["checkout", "-q", base], repo)
    return base


def test_review_reads_branches_and_checks_every_quote(repo):
    base = _two_branches(repo)
    data = br.collect(repo, base, ["fa", "fb"])
    assert data["names"] == {"A": "fa", "B": "fb"}
    assert [e["kind"] for e in data["events"]] == ["task", "commit", "task", "commit"]
    assert "export.py" in data["diffs"]["B"] and data["diffs"]["A"].count("+++ b/app.py") == 1
    fake = FakeSavant(REVIEW)
    result = br.review(data, fake)
    assert [c["key"] for c in result["verified"]] == ["updated-at-format"]
    assert [c["key"] for c in result["rejected"]] == ["made-up"]
    assert fake.calls[0]["response_format"]["type"] == "json_schema"
    report = br.report_markdown(data, result, 0.012)
    assert "1 conflict between branches" in report and "`fb`" in report
    assert "fa:app.py" in report and "checker rejected (1)" in report
    out = br.save(Path(data["repo"]).parent / "review-out", data, result, report)
    assert json.loads((out / "review.json").read_text(encoding="utf-8"))["branches"] == {"A": "fa", "B": "fb"}


def test_review_cli_dry_run_and_missing_key(tmp_path, repo):
    base = _two_branches(repo)
    dry = ct(["review", base, "fa", "fb", "--dry-run"], tmp_path / "home", cwd=repo)
    assert dry.returncode == 0 and "tokens in one request" in dry.stderr
    real = ct(["review", base, "fa", "fb"], tmp_path / "home", cwd=repo)
    assert real.returncode != 0 and "ct init" in real.stderr


# -- ct merge -------------------------------------------------------------------

def _merge_args(team, **kw):
    return argparse.Namespace(team=team, test=kw.get("test", f'"{sys.executable}" -c "pass"'),
                              commit_wip=kw.get("commit_wip", False), no_resolve=True)


def test_merge_combines_branches_and_runs_the_tests(isolated, repo):
    run_dir, meta = product.create_team(repo, ["A", "B"], team_id="m1")
    wa, wb = (Path(meta["worktrees"][x]) for x in "AB")
    (wa / "app.py").write_text(ISO_APP, encoding="utf-8")
    git(["commit", "-q", "-am", "A"], wa)
    (wb / "export.py").write_text(EPOCH_EXPORT, encoding="utf-8")  # left uncommitted
    assert product.cmd_merge(_merge_args("m1")) == 0
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["outcome"]["visible_tests"]["passed"] is True
    merged = isolated / "worktrees" / "m1" / "merged"
    assert not (merged / "export.py").exists()  # uncommitted work is left out by default
    assert product.cmd_merge(_merge_args("m1", commit_wip=True)) == 0
    assert (merged / "export.py").exists() and "ISO-8601" in (merged / "app.py").read_text(encoding="utf-8")
    assert "ct/m1/merged" in git(["branch", "--list", "ct/m1/*"], repo)
    failing = _merge_args("m1", test=f'"{sys.executable}" -c "import sys; sys.exit(3)"')
    assert product.cmd_merge(failing) == 1


def test_merge_reports_conflicts_it_cannot_resolve(isolated, repo):
    run_dir, meta = product.create_team(repo, ["A", "B"], team_id="m2")
    for agent, body in (("A", "def created_at():\n    return 'iso'\n"), ("B", "def created_at():\n    return 0\n")):
        wt = Path(meta["worktrees"][agent])
        (wt / "app.py").write_text(body, encoding="utf-8")
        git(["commit", "-q", "-am", agent], wt)
    assert product.cmd_merge(_merge_args("m2", test=None)) == 1
    outcome = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))["outcome"]
    assert outcome["merged"] == ["A"] and outcome["merge_failed"] == ["B"]


# -- a whole team, live, with fake Claude Code sessions -------------------------

def _transcript(projects, worktree, records):
    d = projects / cc.re.sub(r"[^A-Za-z0-9]", "-", str(Path(worktree).resolve()))
    d.mkdir(parents=True, exist_ok=True)
    (d / "session-1.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _wait_for(pred, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return False


def test_fake_team_end_to_end(isolated, repo, monkeypatch, tmp_path):
    """team new -> sessions work -> tower reviews -> the commit gate blocks B
    once and the message reaches B -> stop -> merge. No API calls."""
    import controltower.llm as llm
    fake = FakeSavant(REVIEW)
    monkeypatch.setattr(llm, "build_clients", lambda s, ledger: (fake, None, None))
    run_dir, meta = product.create_team(repo, ["A", "B"], team_id="e2e",
                                        tickets={"A": {"title": "Timestamps", "text": "Add created_at."},
                                                 "B": {"title": "Export", "text": "Export changed rows."}})
    wa, wb = (Path(meta["worktrees"][x]) for x in "AB")
    (wa / "app.py").write_text(ISO_APP, encoding="utf-8")
    (wb / "export.py").write_text(EPOCH_EXPORT, encoding="utf-8")
    _transcript(cc.PROJECTS, wa, [
        {"type": "user", "message": {"role": "user", "content": "Add created_at."}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "I will store created_at as an ISO-8601 UTC string."}]}}])
    _transcript(cc.PROJECTS, wb, [
        {"type": "user", "message": {"role": "user", "content": "Export changed rows as epoch ms."}}])

    stop, _ = product.start_tower(run_dir, meta, "active")
    try:
        events = run_dir / "events.jsonl"
        seen = lambda: {json.loads(l)["agent"] for l in events.read_text(encoding="utf-8").splitlines()
                        if json.loads(l)["kind"] == "task"} >= {"A", "B"}
        assert _wait_for(seen), "the watcher never read both sessions"
        assert server.list_teams()[0]["status"] == "live"  # the dashboard sees the running tower
        commit = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git commit -am 'export'"}})
        code, msg = cc.hook_pre(run_dir, "B", commit, timeout=30)
        assert code == 2 and "updated-at-format" in msg and "made-up" not in msg
        ctx = json.loads(cc.hook_post(run_dir, "B"))["hookSpecificOutput"]["additionalContext"]
        assert "Parse updated_at as ISO-8601 UTC" in ctx
        assert cc.hook_pre(run_dir, "B", commit, timeout=30)[0] == 0  # blocks once per issue
        assert cc.hook_post(run_dir, "B") is None  # delivered once
    finally:
        stop()
    kinds = [json.loads(l)["kind"] for l in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "issue" in kinds and "run_finished" in kinds
    assert not (run_dir / "tower.alive").exists() and server.list_teams()[0]["status"] == "stopped"
    assert "export.py" in json.loads((run_dir / "final_diffs.json").read_text(encoding="utf-8"))["B"]
    assert product.cmd_merge(_merge_args("e2e", commit_wip=True)) == 0
    assert [t[1]["run_id"] for t in product.teams()] == ["e2e"]


# -- dashboard start page ------------------------------------------------------------

def test_dashboard_lists_teams_and_reviews(isolated, repo):
    import urllib.request
    assert server.list_teams() == [] and server.list_reviews() == []
    product.create_team(repo, ["A", "B"], team_id="d1")
    assert [(t["id"], t["status"]) for t in server.list_teams()] == [("d1", "ready")]
    assert server.list_runs() == []  # nothing to replay until the tower runs
    base = _two_branches(repo)
    data = br.collect(repo, base, ["fa", "fb"])
    result = br.review(data, FakeSavant(REVIEW))
    br.save(isolated / "runs" / "review-1", data, result, br.report_markdown(data, result))
    [rv] = server.list_reviews()
    assert rv["conflicts"] == 1 and rv["rejected"] == 1 and rv["branches"] == {"A": "fa", "B": "fb"}
    assert server._review_dir("review-1") and not server._review_dir("d1")
    assert not server._review_dir("../review-1") and not server._review_dir("review-1/../../x")
    port = product.free_port(8900)
    httpd = server.start_server(port=port)
    try:
        get = lambda path: json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10).read())
        home = get("/api/home")
        assert [t["id"] for t in home["teams"]] == ["d1"] and len(home["reviews"]) == 1
        assert get("/api/review/review-1")["verified"][0]["key"] == "updated-at-format"
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).read().decode("utf-8")
        assert 'id="home"' in page
    finally:
        httpd.shutdown()


def test_watch_mode_never_blocks_a_commit(tmp_path):
    run = tmp_path / "run"
    (run / "mailbox").mkdir(parents=True)
    (run / "issues.json").write_text(json.dumps([{"key": "k", "title": "t", "status": "open",
                                                  "agents": ["A", "B"], "messages": []}]), encoding="utf-8")
    commit = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}})
    (run / "tower_state.json").write_text(json.dumps({"reviewed_seq": 9, "last_seq": 9, "mode": "watch"}))
    assert cc.hook_pre(run, "A", commit, timeout=5) == (0, "")
    (run / "tower_state.json").write_text(json.dumps({"reviewed_seq": 9, "last_seq": 9, "mode": "active"}))
    assert cc.hook_pre(run, "A", commit, timeout=5)[0] == 2


def test_restarting_a_team_keeps_its_live_stream_open(isolated, repo, monkeypatch):
    import controltower.llm as llm
    monkeypatch.setattr(llm, "build_clients", lambda s, ledger: (FakeSavant(REVIEW), None, None))
    run_dir, meta = product.create_team(repo, ["A", "B"], team_id="r1")
    for _ in range(2):
        stop, _ = product.start_tower(run_dir, meta, "active")
        kinds = [json.loads(l)["kind"] for l in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        assert "run_finished" not in kinds and kinds.count("run_started") == 1
        stop()
    assert kinds.count("note") >= 1  # "tower restarted"


def test_launch_allows_only_the_test_command(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(product.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(product.subprocess, "Popen", lambda cmd, **kw: seen.setdefault("cmd", cmd))
    product.launch_claude(tmp_path, "do it", tmp_path / "a.log", "python -m pytest -q")
    tools = seen["cmd"][seen["cmd"].index("--allowedTools") + 1:]
    assert "Bash(python -m pytest -q:*)" in tools and "Bash(python:*)" not in tools
