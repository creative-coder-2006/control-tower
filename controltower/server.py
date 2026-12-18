"""Dashboard server (standard library only): static UI, JSON API and a
server-sent-events stream that tails a live run or replays a recorded one."""

from __future__ import annotations

import json
import mimetypes
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import ROOT, RUNS

STATIC = Path(__file__).resolve().parent / "static"
BENCH = ROOT / "bench" / "results"


def _run_dir(run_id: str) -> Path | None:
    p = (RUNS / run_id).resolve()
    if RUNS.resolve() not in p.parents or not (p / "events.jsonl").exists():
        return None
    return p


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


ALIVE_S = 20  # `ct up` touches tower.alive every 5 s while it runs


def _alive(d: Path) -> bool:
    try:
        return time.time() - (d / "tower.alive").stat().st_mtime < ALIVE_S
    except OSError:
        return False


def _is_team(meta: dict) -> bool:
    return meta.get("kind") == "team" or meta.get("scenario") == "claude-code"


def list_runs() -> list[dict]:
    out = []
    if not RUNS.exists():
        return out
    for d in sorted(RUNS.iterdir(), reverse=True):
        if (d / "events.jsonl").exists():
            meta = _read_json(d / "meta.json", {}) or {}
            summary = _read_json(d / "summary.json")
            finished = summary is not None or bool(meta.get("interrupted"))
            if _is_team(meta):
                if not _tower_ran(d):
                    continue  # merged without a tower: nothing to replay
                finished = not _alive(d)  # a team is live while `ct up` runs for it
            elif not finished:
                with (d / "events.jsonl").open("rb") as f:
                    f.seek(0, 2)
                    f.seek(max(0, f.tell() - 4096))
                    finished = b'"run_finished"' in f.read()
            out.append({"id": d.name, "scenario": meta.get("scenario"), "mode": meta.get("mode"),
                        "title": meta.get("title"), "finished": finished,
                        "interrupted": bool(meta.get("interrupted")),
                        "outcome": (summary or {}).get("outcome")})
    return out


def _tower_ran(d: Path) -> bool:
    """`ct merge` writes to a team's log too; only `ct up` starts it with run_started."""
    try:
        with (d / "events.jsonl").open("rb") as f:
            return b'"run_started"' in f.read(4096)
    except OSError:
        return False


def list_teams() -> list[dict]:
    """Teams made by `ct team new`, including ones whose tower never started."""
    out = []
    if not RUNS.exists():
        return out
    for d in RUNS.iterdir():
        meta = _read_json(d / "meta.json") if d.is_dir() else None
        if not meta or not _is_team(meta):
            continue
        has_events = _tower_ran(d)
        status = "live" if _alive(d) else ("stopped" if has_events else "ready")
        issues = _read_json(d / "issues.json", []) or []
        out.append({"id": d.name, "title": meta.get("title"), "repo": Path(meta.get("repo_path", "")).name,
                    "agents": meta.get("agents", []), "tickets": meta.get("tickets", {}),
                    "created": meta.get("created", 0), "mode": meta.get("mode"), "status": status,
                    "has_events": has_events, "issues": len(issues),
                    "open_issues": sum(1 for i in issues if i.get("status") == "open"),
                    "outcome": (_read_json(d / "summary.json") or {}).get("outcome")})
    return sorted(out, key=lambda t: t["created"], reverse=True)


def list_reviews() -> list[dict]:
    """Branch reviews saved by `ct review`."""
    out = []
    if not RUNS.exists():
        return out
    for d in RUNS.glob("review-*"):
        r = _read_json(d / "review.json")
        if not r:
            continue
        out.append({"id": d.name, "repo": Path(r.get("repo", "")).name, "base": r.get("base"),
                    "branches": r.get("branches", {}), "conflicts": len(r.get("verified", [])),
                    "rejected": len(r.get("rejected", [])), "tokens": r.get("prompt_tokens", 0),
                    "seconds": r.get("seconds"), "created": (d / "review.json").stat().st_mtime})
    return sorted(out, key=lambda r: r["created"], reverse=True)


def _review_dir(review_id: str) -> Path | None:
    p = (RUNS / review_id).resolve()
    if RUNS.resolve() not in p.parents or not p.name.startswith("review-") or not (p / "review.json").exists():
        return None
    return p


def _bench_label(summary: dict) -> str:
    runs = list((summary.get("materialized") or {}).keys())
    titles = []
    for name in runs:
        meta = _read_json(RUNS / name / "meta.json") or {}
        t = (meta.get("title") or meta.get("scenario") or name).split(":")[0]
        if t not in titles:
            titles.append(t)
    return f"{' + '.join(titles) or 'results'} · {len(runs)} team{'s' if len(runs) != 1 else ''}"


def bench_results(result_id: str | None = None) -> dict | None:
    """One results folder (the newest by default) plus the list of all of
    them, so the split-test page can switch between scenarios."""
    if not BENCH.exists():
        return None
    sets = []
    for d in sorted(BENCH.iterdir(), reverse=True):
        summary = _read_json(d / "summary.json") if d.is_dir() else None
        if summary:
            sets.append((d, summary))
    if not sets:
        return None
    chosen = next(((d, s) for d, s in sets if d.name == result_id), sets[0])
    d, summary = chosen
    rows = []
    rp = d / "results.jsonl"
    if rp.exists():
        rows = [json.loads(l) for l in rp.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {"id": d.name, "summary": summary, "rows": rows,
            "sets": [{"id": x.name, "label": _bench_label(s)} for x, s in sets]}


def latest_bench() -> dict | None:
    return bench_results()


class Handler(BaseHTTPRequestHandler):
    server_version = "ControlTower/1.0"
    default_run: str | None = None

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):  # noqa: N802
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        try:
            if not parts or parts == ["index.html"]:
                return self._static("index.html")
            if parts[0] == "bench" or parts == ["bench.html"]:
                return self._static("bench.html")
            if parts[0] == "static":
                return self._static("/".join(parts[1:]))
            if parts[:2] == ["api", "runs"]:
                return self._json({"runs": list_runs(), "default": self.default_run})
            if parts[:2] == ["api", "home"]:
                runs = [r for r in list_runs() if r.get("scenario") != "claude-code"]
                return self._json({"teams": list_teams(), "reviews": list_reviews(), "runs": runs})
            if parts[:2] == ["api", "review"] and len(parts) == 3:
                d = _review_dir(parts[2])
                if d is None:
                    return self._json({"error": "no such review"}, 404)
                return self._json(dict(_read_json(d / "review.json", {}), id=d.name))
            if parts[:2] == ["api", "bench"]:
                return self._json(bench_results((q.get("id") or [None])[0]) or {})
            if parts[:2] == ["api", "run"] and len(parts) >= 3:
                d = _run_dir(parts[2])
                if d is None:
                    return self._json({"error": "no such run"}, 404)
                if len(parts) == 3:
                    return self._json({"id": d.name, "meta": _read_json(d / "meta.json", {}),
                                       "summary": _read_json(d / "summary.json"),
                                       "issues": _read_json(d / "issues.json", [])})
                if parts[3] == "events":
                    since = int(q.get("since", ["0"])[0])
                    return self._json({"events": [e for e in _events(d) if e["seq"] > since]})
                if parts[3] == "review" and len(parts) == 5:
                    rp = d / "reviews" / f"review_{int(parts[4]):02d}.json"
                    return self._json(_read_json(rp, {"error": "no such review"}))
                if parts[3] == "stream":
                    speed = float(q.get("speed", ["0"])[0])
                    since = int(q.get("since", ["0"])[0])
                    return self._stream(d, speed, since)
            return self._json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return None

    def _static(self, rel: str) -> None:
        p = (STATIC / rel).resolve()
        if STATIC.resolve() not in p.parents or not p.is_file():
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send(200, p.read_bytes(), ctype)

    def _stream(self, d: Path, speed: float, since: int) -> None:
        """speed=0: tail the live log. speed>0: replay the recorded log that
        many times faster than real time (long idle gaps are compressed)."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        def emit(ev: dict) -> None:
            self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        if speed > 0:
            prev = None
            for ev in _events(d):
                if ev["seq"] <= since:
                    continue
                if prev is not None:
                    gap = max(0.0, ev.get("t", 0) - prev) / speed
                    time.sleep(min(gap, 2.5))
                prev = ev.get("t", 0)
                emit(ev)
            emit({"kind": "replay_end"})
            return
        path = d / "events.jsonl"
        pos, buf, last_beat, sent = 0, b"", time.time(), since
        while True:
            with path.open("rb") as f:
                f.seek(pos)
                data = f.read()
                pos = f.tell()
            buf += data
            *lines, buf = buf.split(b"\n")  # keep a partly written last line for later
            finished = False
            for raw in lines:
                if not raw.strip():
                    continue
                ev = json.loads(raw.decode("utf-8"))
                if ev["seq"] > sent:
                    emit(ev)
                    sent = ev["seq"]
                if ev.get("kind") == "run_finished":
                    finished = True
            if finished:
                return
            if time.time() - last_beat > 15:
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                last_beat = time.time()
            time.sleep(0.4)


def _events(d: Path) -> list[dict]:
    out = []
    for line in (d / "events.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # browsers drop streams all the time
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def start_server(port: int = 8765, run_dir: Path | None = None, block: bool = False):
    Handler.default_run = run_dir.name if run_dir else None
    httpd = Server(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    if block:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        return httpd
    threading.Thread(target=httpd.serve_forever, name="dashboard", daemon=True).start()
    return httpd
