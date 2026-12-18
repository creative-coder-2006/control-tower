"""Where does the evidence for each found conflict sit in the one-request bundle?

For every verified finding that matched a planted conflict in a benchmark
results folder, this finds every occurrence of each verified quote in the
review material (repository snapshot, activity log, diffs), groups the quotes
by source (each agent, or the repository for team rules), and computes the
smallest stretch of the material that holds at least one quote from every
source: the least a reviewer must see at once to make the same argument.
Positions are converted to tokens with the run's measured density profile.

    python bench/evidence_span.py bench/results/<id>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controltower.bench.conditions import _full_text, load_recorded  # noqa: E402
from controltower.bench.density import Profile  # noqa: E402
from controltower.bench.score import matches  # noqa: E402
from controltower.config import RUNS  # noqa: E402
from controltower.scenario import load as load_scenario  # noqa: E402


def _occurrences(text: str, quote: str, cap: int = 200) -> list[int]:
    words = quote.split()
    if not words:
        return []
    # the verifier tolerates whitespace differences; do the same here
    pattern = r"\s+".join(re.escape(w) for w in words)
    out = []
    for m in re.finditer(pattern, text):
        out.append(m.start())
        if len(out) >= cap:
            break
    return out


def smallest_cover(points: list[tuple[float, str]], groups: set[str]) -> float | None:
    """Smallest distance between first and last point of a stretch that holds
    at least one point from every group (sliding window over sorted points)."""
    points = sorted(points)
    need, have, best, lo = len(groups), {}, None, 0
    for hi, (pos, g) in enumerate(points):
        have[g] = have.get(g, 0) + 1
        while len(have) == need:
            span = pos - points[lo][0]
            best = span if best is None else min(best, span)
            lg = points[lo][1]
            have[lg] -= 1
            if not have[lg]:
                del have[lg]
            lo += 1
    return best


def main(results: Path) -> None:
    rows = [json.loads(l) for l in (results / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    runs = sorted({r["run"] for r in rows})
    ctx = {}
    for name in runs:
        rec = load_recorded(RUNS / name)
        text = _full_text(rec)
        prof = Profile(json.loads((RUNS / name / "density.json").read_text(encoding="utf-8"))["stretches"])
        log_at = text.find("# TEAM ACTIVITY LOG")
        diff_at = text.find("# CURRENT DIFFS")
        planted = load_scenario(rec.meta["scenario"]).planted()["conflicts"]
        ctx[name] = (text, prof, log_at, diff_at, planted)
        print(f"{name}: repository {prof.tokens(0, log_at):,.0f} tokens, activity log "
              f"{prof.tokens(log_at, diff_at - log_at):,.0f}, diffs {prof.tokens(diff_at, len(text) - diff_at):,.0f}")

    by_cond: dict[str, list] = {}
    matched: dict[str, int] = {}
    rule_files: dict[str, dict[str, int]] = {}
    for r in rows:
        text, prof, log_at, diff_at, planted = ctx[r["run"]]
        folder = results / "raw" / r["run"] / r["condition"] / f"r{r['repeat']}"
        for p in sorted(folder.glob("*.json")):
            for v in json.loads(p.read_text(encoding="utf-8")).get("verified", []):
                hit = [c["id"] for c in planted if matches(c, v)]
                if not hit:
                    continue
                matched[r["condition"]] = matched.get(r["condition"], 0) + 1
                points, sections = [], set()
                for e in v.get("evidence", []):
                    if not e.get("verified", True):
                        continue
                    src = e.get("source_agent") or "?"
                    for i in _occurrences(text, e.get("quote", "")):
                        points.append((prof.tokens(0, i), src))
                        sections.add("repo" if i < log_at else ("log" if i < diff_at else "diff"))
                groups = {g for _, g in points}
                if len(groups) < 2:
                    continue
                span = smallest_cover(points, groups)
                by_cond.setdefault(r["condition"], []).append((span, "repo" in groups, hit[0]))
                if "repo" in groups:
                    files = rule_files.setdefault(r["condition"], {})
                    for e in v.get("evidence", []):
                        if e.get("source_agent") == "repo" and e.get("verified", True):
                            f = (e.get("located_ref") or e.get("ref") or "").split(":")[1:2]
                            if f:
                                files[f[0]] = files.get(f[0], 0) + 1
    print()
    for cond, items in sorted(by_cond.items()):
        spans = sorted(sp for sp, _, _ in items)
        rule = [sp for sp, repo, _ in items if repo]
        print(f"{cond}: {matched[cond]} findings matched a planted conflict; {len(items)} quote 2+ sources; smallest stretch "
              f"holding a quote from every source: median {spans[len(spans) // 2]:,.0f} tokens, max "
              f"{spans[-1]:,.0f} (citing a team rule from the repository: {len(rule)})")
        if rule_files.get(cond):
            print(f"    team-rule quotes by file: {rule_files[cond]}")
        per = {}
        for sp, repo, cid in items:
            per.setdefault(cid, []).append(sp)
        print("    by planted conflict (median span): " + ", ".join(
            f"{cid} {sorted(v)[len(v) // 2]:,.0f}" for cid, v in sorted(per.items())))

if __name__ == "__main__":
    main(Path(sys.argv[1]))
