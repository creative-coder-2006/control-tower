import json

from controltower.events import EventLog
from controltower.llm import ChatResult
from controltower.tower import Tower

REVIEW = {
    "conflicts": [
        {"key": "updated-at-format", "kind": "format_mismatch", "severity": "high",
         "title": "created_at written as ISO string but compared as epoch ms",
         "agents": ["A", "B"],
         "evidence": [
             {"ref": "E4", "quote": "I will store created_at as an ISO-8601 UTC string."},
             {"ref": "E3", "quote": "Compare updated_at as epoch milliseconds"},
             {"ref": "B:export.py:3", "quote": 'r["updated_at"] > since_ms'}],
         "why_tests_miss_it": "each side tests its own data",
         "resolution": "Use ISO-8601 UTC strings everywhere (README rule).",
         "messages": [{"to": "B", "text": "Parse updated_at as ISO-8601 UTC, not epoch ms."}]},
        {"key": "made-up", "kind": "contract_mismatch", "severity": "low", "title": "invented",
         "agents": ["A", "B"], "evidence": [{"ref": "E1", "quote": "nothing like this exists anywhere"}],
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


def make_tower(tmp_path, team, mode="active", mailbox=False):
    events, diffs, repo = team
    log = EventLog(tmp_path / "events.jsonl")
    for e in events:
        if e["agent"] != "tower":
            log.append(e["agent"], e["kind"], **{k: v for k, v in e.items()
                                                 if k not in ("seq", "t", "agent", "kind")})
    savant = FakeSavant(REVIEW)
    tower = Tower(log=log, run_dir=tmp_path, savant=savant, snap=None, repo_files=repo,
                  base_ref="abc", agents=["A", "B"], diff_provider=lambda: diffs, mode=mode,
                  gate_timeout=5, mailbox_dir=tmp_path / "mailbox" if mailbox else None)
    return tower, log, savant


def test_review_verifies_and_intervenes(tmp_path, team):
    tower, log, savant = make_tower(tmp_path, team)
    rec = tower.review("test")
    assert [v["key"] for v in rec["verified"]] == ["updated-at-format"]
    assert [r["key"] for r in rec["rejected"]] == ["made-up"]  # invented quote never reaches an agent
    assert savant.calls[0]["response_format"]["type"] == "json_schema"
    assert tower.drain("B") == ["[updated-at-format] Parse updated_at as ISO-8601 UTC, not epoch ms."]
    assert tower.drain("A") == []
    kinds = [e["kind"] for e in log.snapshot()]
    assert "issue" in kinds and "intervention" in kinds and kinds.count("review_done") == 1
    assert (tmp_path / "reviews" / "review_01.json").exists()
    assert json.loads((tmp_path / "issues.json").read_text())[0]["status"] == "open"


def test_same_issue_is_not_raised_twice(tmp_path, team):
    tower, log, _ = make_tower(tmp_path, team)
    tower.review("one")
    tower.drain("B")
    log.append("A", "assistant", text="still working")
    rec = tower.review("two")
    assert rec["new_issue_keys"] == [] and tower.drain("B") == []


def test_gate_blocks_once_per_issue(tmp_path, team):
    tower, log, _ = make_tower(tmp_path, team)
    tower.start()
    try:
        allowed, why = tower.gate("B")  # forces a review first, then blocks
        assert not allowed and "updated-at-format" in why
        allowed, _ = tower.gate("B")
        assert allowed
        assert tower.gate("A")[0] is False  # A is part of the issue too
    finally:
        tower.stop()


def test_watch_mode_never_blocks_or_messages(tmp_path, team):
    tower, _, _ = make_tower(tmp_path, team, mode="watch")
    tower.review("watch")
    assert tower.drain("B") == [] and tower.gate("B") == (True, "")


def test_file_mailbox_for_other_processes(tmp_path, team):
    tower, _, _ = make_tower(tmp_path, team, mailbox=True)
    tower.review("x")
    lines = (tmp_path / "mailbox" / "B.jsonl").read_text().splitlines()
    assert json.loads(lines[0])["key"] == "updated-at-format"
    tower.save_state()
    st = json.loads((tmp_path / "tower_state.json").read_text())
    assert st["reviewed_seq"] >= st["last_seq"]


def test_scrub_catches_truncated_project_paths():
    from controltower.config import ROOT, scrub
    full = str(ROOT)
    cut = full[full.index(ROOT.parts[2]) + 2:]  # starts partway through a folder name
    out = scrub("[... earlier output omitted ...]\nx" + cut + "\\tests\\test_a.py")
    assert out == "[... earlier output omitted ...]\n<project>\\tests\\test_a.py"
    assert scrub(full.replace("\\", "\\\\") + "\\\\a") == "<project>\\\\a"
    assert scrub("no paths here") == "no paths here"


def test_shared_code_rule_never_relies_on_another_branch():
    from controltower.review import INSTRUCTIONS
    rule = next(l for l in INSTRUCTIONS.splitlines() if l.startswith("6."))
    assert "Never tell an agent to call code that another agent will write" in rule
    assert "identical character for character" in rule
    assert "inside its function body" in rule  # imports can't clash at module level
    assert "owner" not in rule.lower()  # the option that failed in runs/sync-active-4


def test_resolutions_keep_every_requirement():
    from controltower.review import INSTRUCTIONS
    rule5 = next(l for l in INSTRUCTIONS.splitlines() if l.startswith("5."))
    assert "must keep every requirement the agents were given" in rule5
    rule6 = next(l for l in INSTRUCTIONS.splitlines() if l.startswith("6."))
    assert "it accepts all of them" in rule6
