import json

from controltower.adapters.claude_code import SessionReader, hook_post, hook_pre, project_dir_for


def test_project_dir_encoding(tmp_path):
    d = project_dir_for(tmp_path)
    assert d.name == "".join(c if c.isalnum() else "-" for c in str(tmp_path.resolve()))


def test_session_reader_converts_records(tmp_path):
    p = tmp_path / "s.jsonl"
    recs = [
        {"type": "user", "message": {"role": "user", "content": "Add an export command"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "use epoch ms", "signature": "x"},
            {"type": "text", "text": "Reading the CLI."},
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "cli.py"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "1| import click"}]}},
        {"type": "user", "message": {"role": "user", "content": "Also add --since"}},
        {"type": "system", "message": {"role": "system", "content": "ignored"}},
    ]
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    events = SessionReader(p, "A").poll()
    kinds = [k for k, _ in events]
    assert kinds == ["task", "assistant", "tool_call", "tool_result", "message"]
    assert events[1][1]["reasoning"] == "use epoch ms"
    assert events[3][1]["name"] == "Read" and events[3][1]["ok"] is True


def test_reader_keeps_partial_lines(tmp_path):
    p = tmp_path / "s.jsonl"
    line = json.dumps({"type": "user", "message": {"role": "user", "content": "Ticket"}})
    p.write_text(line[:10], encoding="utf-8")
    r = SessionReader(p, "A")
    assert r.poll() == []
    p.write_text(line + "\n", encoding="utf-8")
    assert [k for k, _ in r.poll()] == ["task"]


def _run_dir(tmp_path, issues):
    (tmp_path / "mailbox").mkdir()
    (tmp_path / "issues.json").write_text(json.dumps(issues), encoding="utf-8")
    (tmp_path / "tower_state.json").write_text(json.dumps({"reviewed_seq": 50, "last_seq": 40,
                                                           "reviews": 1, "max_reviews": 9}))
    return tmp_path


def test_pre_hook_blocks_commit_once(tmp_path):
    rd = _run_dir(tmp_path, [{"key": "k1", "title": "format", "status": "open", "agents": ["A", "B"],
                              "messages": [{"to": "A", "text": "use ISO"}], "resolution": "ISO"}])
    stdin = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git add -A && git commit -m x"}})
    code, msg = hook_pre(rd, "A", stdin, timeout=3)
    assert code == 2 and "use ISO" in msg
    assert hook_pre(rd, "A", stdin, timeout=3)[0] == 0  # second try goes through
    assert hook_pre(rd, "A", json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}), timeout=3)[0] == 0
    assert hook_pre(rd, "A", json.dumps({"tool_name": "Edit", "tool_input": {}}), timeout=3)[0] == 0


def test_post_hook_delivers_new_messages_once(tmp_path):
    rd = _run_dir(tmp_path, [])
    (rd / "mailbox" / "B.jsonl").write_text(json.dumps({"key": "k1", "text": "parse ISO"}) + "\n")
    out = json.loads(hook_post(rd, "B"))
    assert "parse ISO" in out["hookSpecificOutput"]["additionalContext"]
    assert hook_post(rd, "B") is None
    assert (rd / "mailbox" / "B.delivered.jsonl").exists()
