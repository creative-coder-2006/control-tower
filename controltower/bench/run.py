"""Runs the split test and writes the receipts: every request's raw output,
the verifier's verdicts, the per-condition scores and a RESULTS.md table."""

from __future__ import annotations

import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ..config import CACHE, ROOT, scrub, settings
from ..llm import APIError, Ledger, build_clients
from ..review import RESPONSE_FORMAT, parse_review
from ..scenario import Scenario, load as load_scenario
from ..verify import Sources, verify_review
from .conditions import AGENTIC, CONDITIONS, Req, _full_text, calibrate, load_recorded
from .density import load_or_measure
from .score import materialized, score

BENCH = ROOT / "bench"
# Conditions whose budget is counted in tokens of the material.
SIZED = {"search_agent"}


def seal(sc: Scenario) -> dict:
    """Record the planted list's SHA-256 before the first benchmark call.
    Commit the file it writes before running anything."""
    import hashlib
    from ..review import INSTRUCTIONS
    planted = sc.planted()
    h = sc.planted_hash()
    lines = [f"# Pre-registration: {sc.name}", "",
             f"- planted.json SHA-256: `{h}`",
             f"- hidden probes SHA-256: `{sc.probes_hash()}`",
             f"- tower review instructions SHA-256: `{hashlib.sha256(INSTRUCTIONS.encode('utf-8')).hexdigest()}`",
             f"- sealed (UTC): {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())}",
             f"- conflicts: {len(planted.get('conflicts', []))}", "",
             "The planted conflicts, the matching rules (agents + key terms) and the",
             "materialization patterns below were fixed before any benchmark request was sent,",
             "along with the hidden probes and the tower's review instructions. Re-hash the",
             "files to check none of them has changed since (every run's meta.json records",
             "the same three hashes).", ""]
    if planted.get("hypothesis"):
        lines += ["Hypothesis, as written before the first run:", "", f"> {planted['hypothesis']}", ""]
    for c in planted.get("conflicts", []):
        cat = f"{c['category']}, " if c.get("category") else ""
        lines.append(f"- **{c['id']}** ({cat}{c['kind']}, agents {'+'.join(c['agents'])}): {c['title']}")
    (sc.dir / "PREREGISTRATION.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"sha256": h, "conflicts": len(planted.get("conflicts", []))}


def check_seal(sc: Scenario) -> str:
    p = sc.dir / "PREREGISTRATION.md"
    if not p.exists():
        raise SystemExit(f"{sc.name} is not sealed yet: run `python -m controltower seal {sc.name}` and commit it")
    h = sc.planted_hash()
    if h not in p.read_text(encoding="utf-8"):
        raise SystemExit(f"planted.json changed after it was sealed (now {h[:12]}); refusing to score")
    return h


def _review(client, req, label: str, use_schema: list[bool]):
    kwargs = dict(effort=settings().tower_effort, max_tokens=64_000, label=label)
    if use_schema[0]:
        try:
            return client.complete(req.messages, response_format=RESPONSE_FORMAT, **kwargs)
        except APIError as exc:
            if exc.status != 400:
                raise
            use_schema[0] = False
    return client.complete(req.messages, **kwargs)


def run_bench(run_dirs: list[Path], conditions: list[str], repeats: int = 3,
              concurrency: int = 6, out: Path | None = None, seed: int = 7) -> Path:
    s = settings()
    out = out or BENCH / "results" / time.strftime("%Y%m%d-%H%M%S")
    (out / "raw").mkdir(parents=True, exist_ok=True)
    ledger = Ledger([CACHE / "usage.jsonl", out / "usage.jsonl"], cap_usd=s.spend_cap_usd)
    savant, _, _ = build_clients(s, ledger)
    use_schema = [True]
    recorded = {}
    for rd in run_dirs:
        rec = load_recorded(rd)
        sc = load_scenario(rec.meta["scenario"])
        h = check_seal(sc)
        if rec.meta.get("planted_sha256") not in (None, h):
            raise SystemExit(f"{rd} was recorded against a different planted.json")
        planted = sc.planted()
        live = materialized(planted, rec.diffs, rec.events)
        if set(conditions) & SIZED:  # budgets in measured tokens (density.py)
            rec.profile = load_or_measure(rd, _full_text(rec), savant, label=f"bench:density:{rd.name}")
        recorded[rd.name] = (rec, planted, live)
    # Appending to an earlier results folder: reuse its measured chars/token so
    # every baseline in the folder had the same budget.
    old_cal = {}
    if (out / "summary.json").exists():
        old_cal = json.loads((out / "summary.json").read_text(encoding="utf-8")).get("calibration", {})
        for name, c in old_cal.items():
            if name in recorded:
                recorded[name][0].cpt = c["chars_per_token"]

    jobs = [(name, cond, rep) for name in recorded for cond in conditions for rep in range(1, repeats + 1)]
    random.Random(seed).shuffle(jobs)  # interleave conditions so load spikes hit all of them
    lock = threading.Lock()
    results_path = out / "results.jsonl"

    def job(name: str, cond: str, rep: int) -> dict:
        rec, planted, live = recorded[name]
        src = Sources.build(rec.events, rec.diffs, rec.repo_files)
        verified_all, rejected_all, per_req = [], [], []
        t0 = time.time()
        if cond in AGENTIC:
            runs = [(cond, None, lambda label: AGENTIC[cond](rec, savant, label, effort=s.tower_effort))]
        else:
            reqs_for = CONDITIONS[cond](rec)
            runs = [(req.label, req, lambda label, req=req: _review(savant, req, label, use_schema))
                    for req in reqs_for]
        reqs = runs
        for req_label, req, call in runs:
            label = f"bench:{cond}:{req_label}:r{rep}"
            res = call(label)
            req = req or Req(req_label, [], 128_000)  # agentic: never holds more than its budget
            if cond in AGENTIC:  # the most it held at once, not the sum over its rounds
                context = getattr(res, "largest_call", 0) or req.tokens
            else:
                context = res.prompt_tokens or req.tokens
            try:
                parsed = parse_review(res.content)
            except ValueError as exc:
                parsed = {"conflicts": [], "resolved_keys": [], "notes": f"unparseable: {exc}"}
            verified, rejected = verify_review(parsed, src)
            verified_all += verified
            rejected_all += rejected
            per_req.append({"label": req.label, "tokens_est": req.tokens, "context_tokens": context,
                            "prompt_tokens": res.prompt_tokens,
                            "cached_tokens": res.cached_tokens, "completion_tokens": res.completion_tokens,
                            "latency_s": res.latency, "verified": len(verified), "rejected": len(rejected)})
            raw_dir = out / "raw" / name / cond / f"r{rep}"
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{req.label.replace(':', '_').replace('/', '-')}.json").write_text(json.dumps(
                scrub({"label": req.label, "raw": res.content, "verified": verified, "rejected": rejected}),
                indent=2, ensure_ascii=False), encoding="utf-8")
        # union across requests (per-agent), one entry per key
        seen, union = set(), []
        for v in verified_all:
            k = (v.get("key"), v.get("title"))
            if k not in seen:
                seen.add(k)
                union.append(v)
        sc = score(planted, union, live)
        row = {"run": name, "condition": cond, "repeat": rep, "requests": len(reqs),
               "prompt_tokens": sum(r["prompt_tokens"] for r in per_req),
               "max_request_tokens": max(r["context_tokens"] for r in per_req),
               "completion_tokens": sum(r["completion_tokens"] for r in per_req),
               "wall_s": round(time.time() - t0, 1), "verified": len(union),
               "rejected": len(rejected_all), **sc, "per_request": per_req}
        with lock:
            with results_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(scrub(row), ensure_ascii=False) + "\n")
        print(f"[bench] {name} {cond} r{rep}: found {sc['found']}/{sc['planted']}, "
              f"other {len(sc['other_findings'])}, rejected {len(rejected_all)}")
        return row

    rows = []
    calibration = {}
    if "full" in conditions:
        # Whole-picture trial 1 of each run goes first: Savant's own token count
        # for it sets the characters-per-token used to size every baseline.
        def first(name: str) -> dict:
            row = job(name, "full", 1)
            rec = recorded[name][0]
            calibrate(rec, CONDITIONS["full"](rec)[0].messages, row["per_request"][0]["prompt_tokens"])
            calibration[name] = {"chars_per_token": rec.cpt,
                                 "full_request_tokens": row["per_request"][0]["prompt_tokens"]}
            print(f"[bench] {name}: {calibration[name]['full_request_tokens']:,} tokens in the whole-picture "
                  f"request; baselines sized at {rec.cpt} chars/token")
            return row
        with ThreadPoolExecutor(max_workers=max(1, len(recorded))) as pool:
            rows += list(pool.map(first, list(recorded)))
        jobs = [j for j in jobs if not (j[1] == "full" and j[2] == 1)]
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futs = {pool.submit(job, *j): j for j in jobs}
        for fut in as_completed(futs):
            try:
                rows.append(fut.result())
            except Exception as exc:
                print(f"[bench] job {futs[fut]} failed: {exc!r}")
    categories = {c["id"]: c["category"] for _, planted, _ in recorded.values()
                  for c in planted.get("conflicts", []) if c.get("category")}
    summary = summarize(rows, {name: v[2] for name, v in recorded.items()}, ledger.summary(), categories)
    summary["calibration"] = calibration or old_cal
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "RESULTS.md").write_text(render_results(summary), encoding="utf-8")
    return out


def rescore(out: Path) -> Path:
    """Re-score a finished benchmark from its raw outputs with the current
    scoring code (found/missed rules are the sealed ones; this only matters
    for descriptive counts). Writes results_rescored.jsonl, summary.json and
    RESULTS.md; the original results.jsonl is kept."""
    from ..config import RUNS
    out = Path(out)
    rows = [json.loads(l) for l in (out / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    cache: dict[str, tuple] = {}
    largest: dict[str, int] = {}
    for line in (out / "usage.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            call = json.loads(line)
            cond = call.get("label", "").split(":")[1] if call.get("label", "").startswith("bench:") else ""
            largest[cond] = max(largest.get(cond, 0), call.get("prompt_tokens", 0))
    for row in rows:
        name = row["run"]
        if name not in cache:
            rec = load_recorded(RUNS / name)
            planted = load_scenario(rec.meta["scenario"]).planted()
            cache[name] = (planted, materialized(planted, rec.diffs, rec.events))
        planted, live = cache[name]
        verified = []
        for p in sorted((out / "raw" / name / row["condition"] / f"r{row['repeat']}").glob("*.json")):
            verified += json.loads(p.read_text(encoding="utf-8")).get("verified", [])
        seen, union = set(), []
        for v in verified:
            k = (v.get("key"), v.get("title"))
            if k not in seen:
                seen.add(k)
                union.append(v)
        row.update(score(planted, union, live))
        row["verified"] = len(union)
        if row["condition"] in AGENTIC and row.get("max_request_tokens") == 128_000:
            # recorded before the agent tracked its largest call: use the
            # largest call of that condition in this folder's ledger instead
            row["max_request_tokens"] = largest.get(row["condition"], 128_000)
    (out / "results_rescored.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    usage_rows = [json.loads(l) for l in (out / "usage.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    usage = {"calls": len(usage_rows),
             "run_list_cost_usd": round(sum(r.get("list_cost_usd", 0) for r in usage_rows), 4),
             "prompt": sum(r.get("prompt_tokens", 0) for r in usage_rows),
             "cached": sum(r.get("cached_tokens", 0) for r in usage_rows),
             "completion": sum(r.get("completion_tokens", 0) for r in usage_rows)}
    old = json.loads((out / "summary.json").read_text(encoding="utf-8")) if (out / "summary.json").exists() else {}
    categories = {c["id"]: c["category"] for planted, _ in cache.values()
                  for c in planted.get("conflicts", []) if c.get("category")}
    summary = summarize(rows, {n: c[1] for n, c in cache.items()}, usage, categories)
    summary["calibration"] = old.get("calibration", {})
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "RESULTS.md").write_text(render_results(summary), encoding="utf-8")
    return out


def summarize(rows: list[dict], live: dict, usage: dict, categories: dict | None = None) -> dict:
    """categories: planted conflict id -> category (e.g. "incidental",
    "direct"), when the scenario labels its conflicts."""
    categories = categories or {}
    by = {}
    for r in rows:
        by.setdefault(r["condition"], []).append(r)
    conds = {}
    for cond, rs in by.items():
        planted = sum(r["planted"] for r in rs)
        found = sum(r["found"] for r in rs)
        conds[cond] = {
            "trials": len(rs), "found": found, "planted": planted,
            "recall": round(found / planted, 3) if planted else None,
            "other_findings_per_trial": round(sum(len(r["other_findings"]) for r in rs) / len(rs), 2),
            "rejected_per_trial": round(sum(r["rejected"] for r in rs) / len(rs), 2),
            "requests_per_trial": round(sum(r["requests"] for r in rs) / len(rs), 1),
            "max_request_tokens": max(r["max_request_tokens"] for r in rs),
            "mean_wall_s": round(sum(r["wall_s"] for r in rs) / len(rs), 1),
            "found_by_conflict": _by_conflict(rs),
        }
        if categories:
            cats: dict[str, list[int]] = {}
            for r in rs:
                for cid in r["found_ids"]:
                    cats.setdefault(categories.get(cid, "other"), [0, 0])[0] += 1
                for cid in r["found_ids"] + r["missed_ids"]:
                    cats.setdefault(categories.get(cid, "other"), [0, 0])[1] += 1
            conds[cond]["found_by_category"] = {k: {"found": v[0], "planted": v[1]} for k, v in sorted(cats.items())}
    return {"conditions": conds, "materialized": live, "usage": usage}


def _by_conflict(rows: list[dict]) -> dict:
    out = {}
    for r in rows:
        for cid in r["found_ids"]:
            out[cid] = out.get(cid, 0) + 1
        for cid in r["missed_ids"]:
            out.setdefault(cid, 0)
    return dict(sorted(out.items()))


LABELS = {"full": "Whole picture, one request (Control Tower)",
          "per_agent": "Each agent reviewed on its own",
          "search_agent": "Search agent (targeted search and reads)"}


def render_results(summary: dict) -> str:
    rows = ["| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |",
            "|---|---|---|---|---|"]
    order = ["full", "search_agent", "per_agent"]
    for cond in sorted(summary["conditions"], key=lambda c: order.index(c) if c in order else 9):
        c = summary["conditions"][cond]
        rows.append(f"| {LABELS.get(cond, cond)} | {c['found']}/{c['planted']} "
                    f"({(c['recall'] or 0) * 100:.0f}%) | {c['other_findings_per_trial']} | "
                    f"{c['requests_per_trial']} | {c['max_request_tokens']:,} |")
    cats = sorted({k for c in summary["conditions"].values() for k in c.get("found_by_category", {})})
    if cats:
        rows += ["", "Found, by kind of conflict:", "",
                 "| Condition | " + " | ".join(cats) + " |", "|---|" + "---|" * len(cats)]
        for cond in sorted(summary["conditions"], key=lambda c: order.index(c) if c in order else 9):
            fc = summary["conditions"][cond].get("found_by_category", {})
            rows.append(f"| {LABELS.get(cond, cond)} | " + " | ".join(
                f"{fc[k]['found']}/{fc[k]['planted']}" if k in fc else "-" for k in cats) + " |")
    u = summary["usage"]
    return ("# Split-test results\n\n" + "\n".join(rows) +
            f"\n\nEvery Savant call made for this folder (including token "
            f"measurements): {u['calls']} calls, {u['prompt']:,} prompt tokens "
            f"({u['cached']:,} cached), ${u['run_list_cost_usd']:.2f} at list price.\n")
