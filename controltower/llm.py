"""SubQ API clients: Savant (OpenAI-compatible chat completions) and Snap
(the Decisions API), with streaming, retries, client-side rate limiting and a
list-price spend ledger. Standard library only."""

from __future__ import annotations

import http.client
import json
import random
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# USD per 1M tokens, subq.ai list price. Savant is free during the promo; the
# ledger still records what every call would cost at list price.
PRICES = {
    "subq-savant": {"input": 0.10, "cached": 0.01, "output": 0.50},
    "subq-snap": {"input": 0.0, "cached": 0.0, "output": 0.0},
}
# Measured on Savant: line-numbered code and logs run 2.1-2.9 characters per
# token (prose is closer to 3.6). Estimates only drive rate limiting and the
# dashboard; every recorded number comes from the API's usage field.
CHARS_PER_TOKEN = 2.4


def estimate_tokens(obj) -> int:
    """Cheap token estimate for rate limiting before a request is sent."""
    if obj is None:
        return 0
    if isinstance(obj, str):
        return int(len(obj) / CHARS_PER_TOKEN) + 1
    return int(len(json.dumps(obj, ensure_ascii=False)) / CHARS_PER_TOKEN) + 1


def price_for(model: str) -> dict:
    for prefix, price in PRICES.items():
        if model.startswith(prefix):
            return price
    return {"input": 0.0, "cached": 0.0, "output": 0.0}


def list_cost(model: str, prompt: int, cached: int, completion: int) -> float:
    p = price_for(model)
    uncached = max(prompt - cached, 0)
    return (uncached * p["input"] + cached * p["cached"] + completion * p["output"]) / 1e6


class SpendCapExceeded(RuntimeError):
    pass


class APIError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status = status
        self.body = body


class Ledger:
    """Append-only usage log. Totals come from the first (global) file so the
    spend cap holds across runs; extra files get a copy of each entry."""

    def __init__(self, paths: list[Path], cap_usd: float = float("inf")):
        self.paths = [Path(p) for p in paths]
        self.cap = cap_usd
        self.lock = threading.Lock()
        self.total_usd = 0.0
        self.run_usd = 0.0
        self.calls = 0
        self.tokens = {"prompt": 0, "cached": 0, "completion": 0}
        if self.paths and self.paths[0].exists():
            for line in self.paths[0].read_text(encoding="utf-8").splitlines():
                try:
                    self.total_usd += json.loads(line).get("list_cost_usd", 0.0)
                except json.JSONDecodeError:
                    pass
        for p in self.paths:
            p.parent.mkdir(parents=True, exist_ok=True)

    def check(self) -> None:
        if self.total_usd >= self.cap:
            raise SpendCapExceeded(
                f"List-price spend ${self.total_usd:.2f} reached the cap ${self.cap:.2f} "
                "(raise CT_SPEND_CAP_USD to continue)")

    def record(self, entry: dict) -> dict:
        entry = dict(entry)
        entry["list_cost_usd"] = round(list_cost(
            entry.get("model", ""), entry.get("prompt_tokens", 0),
            entry.get("cached_tokens", 0), entry.get("completion_tokens", 0)), 6)
        entry.setdefault("ts", time.time())
        line = json.dumps(entry, ensure_ascii=False)
        with self.lock:
            self.total_usd += entry["list_cost_usd"]
            self.run_usd += entry["list_cost_usd"]
            self.calls += 1
            self.tokens["prompt"] += entry.get("prompt_tokens", 0)
            self.tokens["cached"] += entry.get("cached_tokens", 0)
            self.tokens["completion"] += entry.get("completion_tokens", 0)
            for p in self.paths:
                with p.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
        return entry

    def summary(self) -> dict:
        with self.lock:
            return {"calls": self.calls, "run_list_cost_usd": round(self.run_usd, 4),
                    "all_runs_list_cost_usd": round(self.total_usd, 4), **self.tokens}


class RateLimiter:
    """Keeps requests inside an organization's limits: concurrent requests,
    concurrent input tokens, input tokens per minute and requests per minute."""

    def __init__(self, concurrency: int, concurrent_input: int, input_tpm: int, rpm: int):
        self.concurrency = concurrency
        self.concurrent_input = concurrent_input
        self.input_tpm = input_tpm
        self.rpm = rpm
        self.cv = threading.Condition()
        self.inflight = 0
        self.inflight_tokens = 0
        self.window: deque[tuple[float, int]] = deque()

    def acquire(self, tokens: int) -> int:
        tokens = max(1, min(tokens, self.concurrent_input, self.input_tpm))
        with self.cv:
            while True:
                now = time.time()
                while self.window and now - self.window[0][0] > 60:
                    self.window.popleft()
                used = sum(t for _, t in self.window)
                if (self.inflight < self.concurrency
                        and self.inflight_tokens + tokens <= self.concurrent_input
                        and used + tokens <= self.input_tpm
                        and len(self.window) < self.rpm):
                    break
                self.cv.wait(timeout=1.0)
            self.inflight += 1
            self.inflight_tokens += tokens
            self.window.append((now, tokens))
        return tokens

    def release(self, tokens: int) -> None:
        with self.cv:
            self.inflight -= 1
            self.inflight_tokens -= tokens
            self.cv.notify_all()


@dataclass
class ChatResult:
    content: str = ""
    reasoning: str = ""
    tool_calls: list = field(default_factory=list)  # [{"id", "name", "arguments"}]
    finish_reason: str | None = None
    usage: dict = field(default_factory=dict)
    latency: float = 0.0
    model: str = ""

    @property
    def prompt_tokens(self) -> int:
        return int(self.usage.get("prompt_tokens") or 0)

    @property
    def cached_tokens(self) -> int:
        details = self.usage.get("prompt_tokens_details") or {}
        return int(details.get("cached_tokens") or 0)

    @property
    def completion_tokens(self) -> int:
        return int(self.usage.get("completion_tokens") or 0)


RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}


class _Endpoint:
    def __init__(self, base_url: str, api_key: str, idle_timeout: float):
        u = urllib.parse.urlparse(base_url)
        self.https = u.scheme == "https"
        self.host = u.hostname or ""
        self.port = u.port
        self.prefix = u.path.rstrip("/")
        self.api_key = api_key
        self.idle_timeout = idle_timeout

    def open(self, path: str, body: dict):
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        conn = cls(self.host, self.port, timeout=self.idle_timeout)
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        conn.request("POST", self.prefix + path, body=payload, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if body.get("stream") else "application/json",
            "User-Agent": "control-tower/0.1",
        })
        resp = conn.getresponse()
        if resp.status != 200:
            text = resp.read().decode("utf-8", "replace")
            conn.close()
            raise APIError(resp.status, text)
        return conn, resp


def _backoff(attempt: int) -> float:
    return min(120.0, 2.0 * (2 ** attempt)) * (0.5 + random.random())


# A 429 for concurrency ("N requests in progress at a time") clears as soon as
# any other request finishes. Exponential backoff loses that race to callers
# that ask again at once (one agent once waited out all its retries while the
# others kept the slots), so concurrency refusals are retried quickly, with
# jitter, for up to this long before giving up.
BUSY_PATIENCE_S = 3600.0


def _busy(e: "APIError") -> bool:
    return e.status == 429 and "concurrent" in str(e).lower()


class ChatClient:
    """OpenAI-compatible /chat/completions client tuned for very long prompts."""

    def __init__(self, base_url: str, api_key: str, model: str, *,
                 limiter: RateLimiter | None = None, ledger: Ledger | None = None,
                 timeout: float = 3600.0, idle_timeout: float = 2400.0,
                 max_retries: int = 8, label: str = "savant"):
        self.endpoint = _Endpoint(base_url, api_key, idle_timeout)
        self.model = model
        self.limiter = limiter
        self.ledger = ledger
        self.timeout = timeout
        self.max_retries = max_retries
        self.label = label

    def complete(self, messages: list[dict], *, tools: list | None = None,
                 response_format: dict | None = None, effort: str | None = None,
                 max_tokens: int | None = None, cache_key: str | None = None,
                 stream: bool = True, label: str | None = None,
                 on_delta: Callable[[str, str], None] | None = None,
                 meta: dict | None = None) -> ChatResult:
        body: dict = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
        if response_format:
            body["response_format"] = response_format
        if effort:
            body["reasoning_effort"] = effort
        if max_tokens:
            body["max_tokens"] = max_tokens
        if cache_key:
            body["prompt_cache_key"] = cache_key
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        est = estimate_tokens(messages) + estimate_tokens(tools)
        attempt = 0
        first = time.time()
        while True:
            if self.ledger:
                self.ledger.check()
            held = self.limiter.acquire(est) if self.limiter else 0
            t0 = time.time()
            try:
                res = self._send(body, stream, on_delta, t0)
                if not res.content and not res.tool_calls and not res.prompt_tokens:
                    # Under load the API can accept a request, hold it, then end
                    # the stream without sending anything. That is a failed
                    # request, not an empty answer: retry it.
                    raise APIError(502, "empty response: the stream ended before any data")
                res.latency = round(time.time() - t0, 2)
                res.model = res.model or self.model
                if self.ledger:
                    self.ledger.record({
                        "label": label or self.label, "model": self.model,
                        "prompt_tokens": res.prompt_tokens, "cached_tokens": res.cached_tokens,
                        "completion_tokens": res.completion_tokens, "latency_s": res.latency,
                        "est_prompt_tokens": est, "attempts": attempt + 1, **(meta or {})})
                return res
            except APIError as e:
                if _busy(e) and time.time() - first < BUSY_PATIENCE_S:
                    time.sleep(1.0 + 4.0 * random.random())
                    continue
                if e.status in RETRY_STATUS and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(_backoff(attempt))
                    continue
                raise
            except (TimeoutError, OSError, http.client.HTTPException, ValueError):
                if attempt < self.max_retries:
                    attempt += 1
                    time.sleep(_backoff(attempt))
                    continue
                raise
            finally:
                if self.limiter:
                    self.limiter.release(held)

    # -- transport -------------------------------------------------------
    def _send(self, body: dict, stream: bool, on_delta, t0: float) -> ChatResult:
        conn, resp = self.endpoint.open("/chat/completions", body)
        try:
            if not stream:
                return parse_completion(json.loads(resp.read().decode("utf-8")))
            return parse_stream(_lines(resp, t0, self.timeout), on_delta)
        finally:
            conn.close()


def _lines(resp, t0: float, timeout: float):
    while True:
        if time.time() - t0 > timeout:
            raise TimeoutError(f"request exceeded {timeout:.0f}s")
        raw = resp.readline()
        if not raw:
            return
        yield raw.decode("utf-8", "replace").rstrip("\r\n")


def parse_completion(data: dict) -> ChatResult:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = [{"id": c.get("id") or f"call_{i}", "name": (c.get("function") or {}).get("name", ""),
              "arguments": (c.get("function") or {}).get("arguments", "")}
             for i, c in enumerate(msg.get("tool_calls") or [])]
    return ChatResult(content=msg.get("content") or "",
                      reasoning=msg.get("reasoning_content") or msg.get("reasoning") or "",
                      tool_calls=calls, finish_reason=choice.get("finish_reason"),
                      usage=data.get("usage") or {}, model=data.get("model", ""))


def parse_stream(lines, on_delta=None) -> ChatResult:
    """Accumulate an OpenAI-style SSE stream (content, reasoning, tool calls, usage)."""
    res = ChatResult()
    content: list[str] = []
    reasoning: list[str] = []
    calls: dict[int, dict] = {}
    for line in lines:
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        if chunk.get("error"):
            raise APIError(500, json.dumps(chunk["error"]))
        if chunk.get("usage"):
            res.usage = chunk["usage"]
        res.model = chunk.get("model", res.model)
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                content.append(delta["content"])
                if on_delta:
                    on_delta("content", delta["content"])
            r = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(r, str) and r:
                reasoning.append(r)
                if on_delta:
                    on_delta("reasoning", r)
            for tc in delta.get("tool_calls") or []:
                slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                res.finish_reason = choice["finish_reason"]
    res.content = "".join(content)
    res.reasoning = "".join(reasoning)
    res.tool_calls = [dict(v, id=v["id"] or f"call_{k}") for k, v in sorted(calls.items())]
    return res


class SnapClient:
    """SubQ Snap (Decisions API): typed answers with probabilities."""

    def __init__(self, base_url: str, api_key: str, model: str = "subq-snap-1.3", *,
                 ledger: Ledger | None = None, timeout: float = 120.0, max_retries: int = 5):
        self.endpoint = _Endpoint(base_url, api_key, timeout)
        self.model = model
        self.ledger = ledger
        self.max_retries = max_retries

    def decide(self, state: str, questions: dict, label: str = "snap") -> dict:
        body = {"model": self.model, "state": state, "questions": questions}
        attempt = 0
        while True:
            t0 = time.time()
            try:
                conn, resp = self.endpoint.open("/systemone", body)
                try:
                    data = json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()
                usage = data.get("usage") or {}
                if self.ledger:
                    self.ledger.record({"label": label, "model": self.model,
                                        "prompt_tokens": usage.get("input_tokens", 0),
                                        "completion_tokens": usage.get("output_tokens", 0),
                                        "latency_s": round(time.time() - t0, 2)})
                return data.get("answers") or {}
            except APIError as e:
                if e.status in RETRY_STATUS and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(_backoff(attempt))
                    continue
                raise
            except (TimeoutError, OSError, http.client.HTTPException):
                if attempt < self.max_retries:
                    attempt += 1
                    time.sleep(_backoff(attempt))
                    continue
                raise


def build_clients(s, ledger: Ledger):
    """Savant (tower), worker and Snap clients sharing one rate limiter."""
    limiter = RateLimiter(s.savant_concurrency, s.savant_concurrent_input,
                          s.savant_input_tpm, s.savant_rpm)
    savant = ChatClient(s.base_url, s.api_key, s.savant_model, limiter=limiter, ledger=ledger,
                        timeout=s.request_timeout, idle_timeout=s.idle_timeout, label="tower")
    same_pool = s.worker_base_url == s.base_url and s.worker_model == s.savant_model
    worker = ChatClient(s.worker_base_url, s.worker_api_key or s.api_key, s.worker_model,
                        limiter=limiter if same_pool else None, ledger=ledger,
                        timeout=s.request_timeout, idle_timeout=s.idle_timeout, label="worker")
    snap = SnapClient(s.base_url, s.api_key, s.snap_model, ledger=ledger)
    return savant, worker, snap
