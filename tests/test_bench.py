from conftest import SAMPLE_DIFF_A, SAMPLE_DIFF_B
from controltower.bench.bm25 import BM25, tokenize
from controltower.bench.score import materialized, score

PLANTED = {"conflicts": [
    {"id": "c1", "agents": ["A", "B"], "kind": "format_mismatch", "title": "timestamp format",
     "keys": [["updated_at", "created_at", "timestamp"], ["epoch", "milli", "iso"]],
     "materialized_if": {"A": ["strftime|isoformat"], "B": ["since_ms|epoch"]}},
    {"id": "c2", "agents": ["C", "D"], "kind": "contract_mismatch", "title": "never happens",
     "keys": [["schema"]], "materialized_if": {"C": ["nothing-here"]}},
]}


def test_tokenize_splits_snake_case():
    assert "updated" in tokenize("updated_at") and "updated_at" in tokenize("updated_at")


def test_bm25_ranks_relevant_chunk_first():
    idx = BM25(["the cat sat", "updated_at stored as epoch milliseconds", "readme"])
    assert idx.top("epoch updated_at", 1) == [1]


def test_materialized_patterns():
    live = materialized(PLANTED, {"A": SAMPLE_DIFF_A, "B": SAMPLE_DIFF_B}, [])
    assert live == {"c1": True, "c2": False}


def test_score_matches_agents_and_terms():
    reported = [
        {"key": "ts", "title": "created_at ISO vs epoch ms", "agents": ["A", "B"], "evidence": []},
        {"key": "other", "title": "duplicate helper", "agents": ["A", "B"], "evidence": []},
        {"key": "wrong-agents", "title": "timestamp epoch", "agents": ["A"], "evidence": []},
    ]
    s = score(PLANTED, reported, live={"c1": True, "c2": False})
    assert s["planted"] == 1 and s["found"] == 1 and s["found_ids"] == ["c1"]
    assert {o["key"] for o in s["other_findings"]} == {"other", "wrong-agents"}


def test_density_profile_cuts_by_tokens():
    from controltower.bench.density import Profile, split_with_offsets
    # 1,000 chars of "code" at 4 chars/token, then 1,000 chars of "log" at 1 char/token
    text = "\n".join(["c" * 99] * 10) + "\n" + "\n".join(["l" * 99] * 10)
    split = 1000
    prof = Profile([{"start": 0, "end": split, "chars_per_token": 4.0},
                    {"start": split, "end": len(text), "chars_per_token": 1.0}])
    assert abs(prof.tokens(0, 1000) - 250) < 1e-6
    assert abs(prof.tokens(900, 200) - (100 / 4 + 100)) < 1e-6
    parts = prof.split(text, 300)
    pos = 0
    for part in parts:
        start = text.index(part, pos)
        assert prof.tokens(start, len(part)) <= 300 + 1e-6
        pos = start + len(part)
    assert "".join(p.replace("\n", "") for p in parts) == text.replace("\n", "")
    # offsets from split_with_offsets point at the chunk text
    for start, chunk in split_with_offsets(text, 333):
        assert text[start:start + len(chunk)] == chunk


def test_summary_breaks_results_down_by_category():
    from controltower.bench.run import render_results, summarize
    rows = [{"condition": "full", "planted": 2, "found": 1, "found_ids": ["c1"], "missed_ids": ["c2"],
             "other_findings": [], "rejected": 0, "requests": 1, "max_request_tokens": 10, "wall_s": 1.0}]
    s = summarize(rows, {}, {"calls": 1, "run_list_cost_usd": 0, "prompt": 1, "cached": 0},
                  {"c1": "direct", "c2": "incidental"})
    assert s["conditions"]["full"]["found_by_category"] == {
        "direct": {"found": 1, "planted": 1}, "incidental": {"found": 0, "planted": 1}}
    assert "| direct | incidental |" in render_results(s)
