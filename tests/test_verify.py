from controltower.verify import Sources, check_evidence, norm, verify_conflict


def test_norm_strips_line_numbers_and_space():
    assert norm("  12+| return   x\n 13 | y") == "return x y"


def test_event_quote_verified(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "E3", "quote": "Compare updated_at as epoch milliseconds"}, src)
    assert e["verified"] and e["source_agent"] == "B" and e["located_ref"] == "E3"


def test_wrong_event_ref_is_relocated_to_real_source(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "E1", "quote": "store created_at as an ISO-8601 UTC string"}, src)
    assert e["verified"] and e["located_ref"] == "E4" and e["source_agent"] == "A"


def test_diff_line_quote(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "B:export.py:3", "quote": 'r["updated_at"] > since_ms'}, src)
    assert e["verified"] and e["source_agent"] == "B"


def test_repo_quote(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "repo:README.md:2", "quote": "Timestamps are ISO-8601 UTC strings."}, src)
    assert e["verified"] and e["source_agent"] == "repo"


def test_invented_quote_rejected(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "E3", "quote": "use seconds since 1970 everywhere"}, src)
    assert not e["verified"]


def test_ellipsis_quote(team):
    src = Sources.build(*team)
    e = check_evidence({"ref": "E3", "quote": "Compare updated_at ... the mobile app needs it"}, src)
    assert e["verified"]


def test_conflict_needs_two_agents(team):
    src = Sources.build(*team)
    one_sided = {"key": "k", "kind": "format_mismatch", "title": "t", "agents": ["A", "B"],
                 "evidence": [{"ref": "E3", "quote": "Compare updated_at as epoch milliseconds"},
                              {"ref": "B:export.py:2", "quote": "updated_at is epoch milliseconds"}]}
    assert not verify_conflict(one_sided, src)["verified"]
    two_sided = dict(one_sided, evidence=one_sided["evidence"] + [
        {"ref": "A:app.py:3", "quote": 'strftime("%Y-%m-%dT%H:%M:%SZ")'}])
    v = verify_conflict(two_sided, src)
    assert v["verified"] and v["evidence_agents"] == ["A", "B"]


def test_rule_violation_needs_agent_evidence(team):
    src = Sources.build(*team)
    c = {"key": "r", "kind": "rule_violation", "title": "t", "agents": ["B"],
         "evidence": [{"ref": "repo:README.md:2", "quote": "Timestamps are ISO-8601 UTC strings."},
                      {"ref": "B:export.py:2", "quote": "updated_at is epoch milliseconds"}]}
    assert verify_conflict(c, src)["verified"]
