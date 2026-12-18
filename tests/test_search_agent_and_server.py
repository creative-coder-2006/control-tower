import json
import urllib.request

from controltower import server as server_mod
from controltower.bench.conditions import Recorded, search_agent
from controltower.llm import ChatResult


class ScriptedClient:
    """Searches once, reads two chunks, then answers."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, tools=None, **kw):
        self.calls += 1
        if self.calls == 1:
            return ChatResult(tool_calls=[{"id": "s", "name": "search", "arguments": '{"query": "epoch updated_at"}'}],
                              usage={"prompt_tokens": 100, "completion_tokens": 5})
        if self.calls == 2:
            return ChatResult(tool_calls=[{"id": "r", "name": "read", "arguments": '{"ids": [0, 0, 999]}'}],
                              usage={"prompt_tokens": 200, "completion_tokens": 5})
        assert any(m.get("role") == "tool" and "[0]" in m.get("content", "") for m in messages)
        return ChatResult(content='{"conflicts": [], "resolved_keys": [], "notes": "none"}',
                          usage={"prompt_tokens": 300, "completion_tokens": 9})


def test_search_agent_budgeted_tools(team):
    events, diffs, repo = team
    rec = Recorded(run_dir=None, meta={"base_ref": "abc"}, events=events, diffs=diffs,
                   repo_files=repo, agents=["A", "B"])
    res = search_agent(rec, ScriptedClient(), "t")
    assert json.loads(res.content)["notes"] == "none"
    assert res.usage["prompt_tokens"] == 600 and res.read_chunks == 1


def test_calibration_from_real_token_count(team):
    from controltower.bench.conditions import calibrate, full, message_chars
    events, diffs, repo = team
    rec = Recorded(run_dir=None, meta={"base_ref": "abc"}, events=events, diffs=diffs,
                   repo_files=repo, agents=["A", "B"])
    msgs = full(rec)[0].messages
    chars = message_chars(msgs)
    assert calibrate(rec, msgs, chars // 3) == round(0.97 * chars / (chars // 3), 3)
    assert 2.8 < rec.cpt < 3.0  # 97% of the measured 3 chars/token


def test_server_lists_runs_and_events(tmp_path, monkeypatch):
    run = tmp_path / "runs" / "r1"
    run.mkdir(parents=True)
    (run / "events.jsonl").write_text(json.dumps({"seq": 1, "t": 0, "agent": "tower", "kind": "run_started"}) + "\n")
    (run / "meta.json").write_text(json.dumps({"scenario": "s", "mode": "active"}))
    monkeypatch.setattr(server_mod, "RUNS", tmp_path / "runs")
    httpd = server_mod.start_server(port=0)
    port = httpd.server_address[1]
    try:
        runs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs"))
        assert runs["runs"][0]["id"] == "r1"
        evs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/run/r1/events?since=0"))
        assert evs["events"][0]["kind"] == "run_started"
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
        assert "Control Tower" in page
        assert urllib.request.urlopen(f"http://127.0.0.1:{port}/api/run/../../etc").status in (200, 404)
    except urllib.error.HTTPError as e:
        assert e.code == 404
    finally:
        httpd.shutdown()
