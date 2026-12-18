"""Token density along the review material, measured instead of assumed.

Code and logs tokenize at very different rates: in the sqlite-utils runs the
repository snapshot holds about 3.3 characters per token, but stretches of
the activity log (JSON tool results, line-numbered reads) hold under 2. A
budget is sized by a measured profile: the material is cut into probe slices,
each slice's prompt_tokens is read back from the API once, and the profile
(characters per token for each stretch of the material) is cached next to the
recording."""

from __future__ import annotations

import json
from pathlib import Path

PROBE_SYSTEM = "Reply with the single word OK."


def split_with_offsets(text: str, max_chars: int) -> list[tuple[int, str]]:
    """Like conditions._split_lines, but each chunk carries its start offset
    in `text`, so a chunk's token count can be read off a density profile."""
    out, cur, cur_start, size, pos = [], [], 0, 0, 0
    for line in text.split("\n"):
        if size + len(line) + 1 > max_chars and cur:
            out.append((cur_start, "\n".join(cur)))
            cur, size, cur_start = [], 0, pos
        while len(line) > max_chars:  # a single enormous line
            out.append((pos, line[:max_chars]))
            pos += max_chars
            line = line[max_chars:]
            cur_start = pos
        if not cur:
            cur_start = pos
        cur.append(line)
        size += len(line) + 1
        pos += len(line) + 1
    if cur:
        out.append((cur_start, "\n".join(cur)))
    return out


class Profile:
    """Characters per token for consecutive stretches of one text."""

    def __init__(self, stretches: list[dict]):
        # each: {"start": int, "end": int, "chars_per_token": float}
        self.stretches = sorted(stretches, key=lambda s: s["start"])

    def cpt_at(self, offset: int) -> float:
        for s in self.stretches:
            if offset < s["end"]:
                return s["chars_per_token"]
        return self.stretches[-1]["chars_per_token"]

    def tokens(self, start: int, length: int) -> float:
        """Estimated tokens of text[start:start+length]."""
        total, pos, end = 0.0, start, start + length
        for s in self.stretches:
            if s["end"] <= pos:
                continue
            seg_end = min(end, s["end"])
            if seg_end > pos:
                total += (seg_end - pos) / s["chars_per_token"]
                pos = seg_end
            if pos >= end:
                break
        if pos < end:  # past the last stretch
            total += (end - pos) / self.stretches[-1]["chars_per_token"]
        return total

    def split(self, text: str, max_tokens: float) -> list[str]:
        """Consecutive line-aligned windows of at most `max_tokens` each."""
        out, cur, size, pos = [], [], 0.0, 0
        for line in text.split("\n"):
            t = self.tokens(pos, len(line) + 1)
            if size + t > max_tokens and cur:
                out.append("\n".join(cur))
                cur, size = [], 0.0
            while self.tokens(pos, len(line)) > max_tokens:  # an enormous line
                n = max(1, int(max_tokens * self.cpt_at(pos)))
                out.append(line[:n])
                pos += n
                line = line[n:]
            t = self.tokens(pos, len(line) + 1)
            cur.append(line)
            size += t
            pos += len(line) + 1
        if cur:
            out.append("\n".join(cur))
        return out

    def to_json(self) -> list[dict]:
        return self.stretches


def measure(text: str, client, label: str, probe_tokens: int = 100_000, cpt_guess: float = 2.7) -> Profile:
    """Send the text in probe slices (about `probe_tokens` each at the guessed
    rate) and read each slice's prompt_tokens back. The fixed overhead (system
    prompt and wrapper) is measured with an empty probe and subtracted."""
    base = client.complete([{"role": "system", "content": PROBE_SYSTEM},
                            {"role": "user", "content": "(empty)"}],
                           effort="low", max_tokens=16, label=f"{label}:overhead")
    overhead = base.prompt_tokens
    stretches = []
    for start, chunk in split_with_offsets(text, int(probe_tokens * cpt_guess)):
        res = client.complete([{"role": "system", "content": PROBE_SYSTEM},
                               {"role": "user", "content": chunk}],
                              effort="low", max_tokens=16, label=f"{label}:probe")
        tok = max(1, res.prompt_tokens - overhead)
        stretches.append({"start": start, "end": start + len(chunk),
                          "chars_per_token": round(len(chunk) / tok, 4), "tokens": tok})
    return Profile(stretches)


def load_or_measure(run_dir: Path, text: str, client, label: str) -> Profile:
    """The profile is cached per recording; it is only valid for the exact
    text it was measured on, so the text's length and hash are checked."""
    import hashlib
    path = Path(run_dir) / "density.json"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("sha256") == digest:
            return Profile(data["stretches"])
    prof = measure(text, client, label)
    path.write_text(json.dumps({"sha256": digest, "chars": len(text),
                                "tokens": round(sum(s["tokens"] for s in prof.stretches)),
                                "stretches": prof.to_json()}, indent=1), encoding="utf-8")
    return prof
