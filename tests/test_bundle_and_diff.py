from conftest import SAMPLE_DIFF_A, SAMPLE_DIFF_B
from controltower.bundle import Bundle, render_event, render_log
from controltower.repo import diff_index, parse_diff, render_diff, render_snapshot


def test_parse_and_render_diff_numbers_new_lines():
    files = parse_diff(SAMPLE_DIFF_A)
    assert files[0].path == "app.py"
    idx = diff_index("A", SAMPLE_DIFF_A)
    assert idx["app.py"][3].strip().startswith("return now().strftime")
    text = render_diff("A", SAMPLE_DIFF_A)
    assert "=== DIFF A:app.py ===" in text
    assert "    3+| " in text and "-| " in text


def test_new_file_marked():
    files = parse_diff(SAMPLE_DIFF_B)
    assert files[0].new_file and files[0].path == "export.py"


def test_render_snapshot_has_line_numbers():
    out = render_snapshot({"a.py": "x = 1\ny = 2\n"})
    assert "=== FILE repo:a.py (2 lines) ===" in out and "2| y = 2" in out


def test_reads_identical_to_base_are_elided():
    ev = {"seq": 7, "t": 3, "agent": "A", "kind": "tool_result", "name": "read_files", "ok": True,
          "output": "1| huge file", "reads": [{"path": "a.py", "start": 1, "end": 9, "same_as_base": True}]}
    assert "elided" in render_event(ev)
    assert "huge file" in render_event(ev, elide_reads=False)


def test_tower_events_not_in_log(team):
    events, _, _ = team
    log = render_log(events)
    assert "[E3 " in log and "triage" not in log


def test_bundle_order_and_stats(team):
    events, diffs, repo = team
    b = Bundle("instr", render_snapshot(repo), render_log(events), "diffs", "(none)", "task", base="abc")
    msgs = b.messages()
    assert msgs[0]["role"] == "system"
    names = [p["text"].split("\n")[0] for p in msgs[1]["content"]]
    assert names[0].startswith("# REPOSITORY") and names[1].startswith("# TEAM ACTIVITY")
    s = b.stats()
    assert s["total"] == sum(v for k, v in s.items() if k != "total")
