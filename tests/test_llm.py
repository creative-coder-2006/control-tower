import json

import pytest

from controltower.llm import Ledger, RateLimiter, SpendCapExceeded, list_cost, parse_stream


def sse(obj):
    return "data: " + json.dumps(obj)


def test_parse_stream_content_reasoning_tools_usage():
    lines = [
        ": keep-alive",
        sse({"choices": [{"delta": {"role": "assistant"}}]}),
        sse({"choices": [{"delta": {"reasoning_content": "think "}}]}),
        sse({"choices": [{"delta": {"content": "Hello"}}]}),
        sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "read_", "arguments": '{"pa'}}]}}]}),
        sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "files", "arguments": 'th": 1}'}}]}}]}),
        sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        sse({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 7,
                                      "prompt_tokens_details": {"cached_tokens": 40}}}),
        "data: [DONE]",
    ]
    r = parse_stream(iter(lines))
    assert r.content == "Hello" and r.reasoning == "think "
    assert r.tool_calls == [{"id": "c1", "name": "read_files", "arguments": '{"path": 1}'}]
    assert (r.prompt_tokens, r.cached_tokens, r.completion_tokens) == (100, 40, 7)
    assert r.finish_reason == "tool_calls"


def test_list_cost_uses_cached_rate():
    # 1M uncached in + 1M cached + 1M out at $0.10 / $0.01 / $0.50
    assert list_cost("subq-savant-1.4", 2_000_000, 1_000_000, 1_000_000) == pytest.approx(0.61)


def test_ledger_cap(tmp_path):
    led = Ledger([tmp_path / "u.jsonl"], cap_usd=0.5)
    led.record({"model": "subq-savant-1.4", "prompt_tokens": 6_000_000, "completion_tokens": 0})
    with pytest.raises(SpendCapExceeded):
        led.check()
    again = Ledger([tmp_path / "u.jsonl"], cap_usd=0.5)  # totals survive restarts
    assert again.total_usd == pytest.approx(0.6)


def test_rate_limiter_counts_and_releases():
    rl = RateLimiter(concurrency=2, concurrent_input=1000, input_tpm=10_000, rpm=10)
    a = rl.acquire(600)
    b = rl.acquire(300)
    assert rl.inflight == 2 and rl.inflight_tokens == 900
    rl.release(a)
    rl.release(b)
    assert rl.inflight == 0 and rl.inflight_tokens == 0


def test_concurrency_refusals_are_waited_out(monkeypatch):
    from controltower import llm

    client = llm.ChatClient("http://127.0.0.1:9/v1", "k", "subq-savant-1.4", max_retries=2)
    calls = {"n": 0}
    busy = ('{"error":{"message":"Concurrent requests limit exceeded for model \'subq-savant-1.4\': '
            'the limit is 10 requests in progress at a time."}}')

    def fake_send(body, stream, on_delta, t0):
        calls["n"] += 1
        if calls["n"] <= 12:  # far more refusals than max_retries allows for other errors
            raise llm.APIError(429, busy)
        return llm.ChatResult(content="ok", usage={"prompt_tokens": 5, "completion_tokens": 1})

    slept = []
    monkeypatch.setattr(client, "_send", fake_send)
    monkeypatch.setattr(llm.time, "sleep", lambda s: slept.append(s))
    res = client.complete([{"role": "user", "content": "hi"}])
    assert res.content == "ok" and calls["n"] == 13
    assert max(slept) <= 5.0  # quick, jittered retries, not exponential backoff

    calls["n"] = 0
    monkeypatch.setattr(client, "_send", lambda *a: (_ for _ in ()).throw(llm.APIError(500, "boom")))
    import pytest
    with pytest.raises(llm.APIError):
        client.complete([{"role": "user", "content": "hi"}])


def test_an_empty_stream_is_retried_not_returned(monkeypatch):
    from controltower import llm

    client = llm.ChatClient("http://127.0.0.1:9/v1", "k", "subq-savant-1.4", max_retries=3)
    calls = {"n": 0}

    def fake_send(body, stream, on_delta, t0):
        calls["n"] += 1
        if calls["n"] <= 2:  # the server closed the stream without any data
            return llm.ChatResult(content="", usage={})
        return llm.ChatResult(content="{}", usage={"prompt_tokens": 7, "completion_tokens": 1})

    monkeypatch.setattr(client, "_send", fake_send)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    res = client.complete([{"role": "user", "content": "hi"}])
    assert res.content == "{}" and calls["n"] == 3
