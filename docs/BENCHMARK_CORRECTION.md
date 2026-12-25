# Benchmark reporting correction

**December 26, 2026.** Entries for the Contextmaxxing Competition closed on December 18. This correction was added after that. It changes the README, adds this note, and puts back the original result files, one recorded hash and the dashboard labels for the missing methods. How the tool works, the scenarios and the scoring rules are unchanged.

## What was missing

The split test compared six ways of reviewing a team's work. The README table showed three and left out:

- **Windows:** the same material read in consecutive 128K-token windows.
- **Retrieval, tickets as queries:** BM25 retrieval into 128K tokens, searching with each agent's ticket and a short description of coordination problems.
- **Retrieval, generic queries:** the same retrieval, searching only with the tower's generic descriptions of coordination problems.

The result tables and data in `bench/results/`, and the dashboard that reads them, had also been cut to the other three. They are back to the originals. The demo video, launch thread and images still show the shorter comparison.

On December 25, commit `12e984a` deleted 48 raw output files from the `sync-off-1` recording. They are back, so `python ct.py rescore` reproduces the published sqlite-utils scores again.

## Full results

Planted conflicts caught, with three trials per recording and the same model, instructions and checker:

| Condition | sqlite-utils | Python-Markdown, held out | 8 agents, 1.4M tokens | Total |
|---|---|---|---|---|
| Same material in consecutive 128K-token windows | 45/45 | 12/18 | 15/18 | **72/81** |
| Retrieval into 128K tokens, tickets as queries | 42/45 | 17/18 | 13/18 | **72/81** |
| Whole picture, one request (Control Tower) | 42/45 | 14/18 | 13/18 | **69/81** |
| Retrieval into 128K tokens, generic queries | 39/45 | 16/18 | 11/18 | **66/81** |
| Search agent, up to 128K tokens | 17/45 | 9/18 | 5/18 | **31/81** |
| Each agent reviewed on its own | 0/45 | 1/18 | 0/18 | **1/81** |

The windows took 6 to 12 requests per review. No window or retrieval request went over 122,000 tokens.

The eight-agent scenario was designed to test whether short-context methods miss "incidental" conflicts. On those, the windows caught 9 of 12, one request 7, ticket-guided retrieval 7, generic retrieval 5 and the search agent 2.

## What the results support

- **Reviewing the whole team together catches conflicts that per-agent review misses.** One request caught 69 of 81. Reviewing each agent on its own caught 1 of 81.
- **One long request was not more accurate.** The windows and ticket-guided retrieval did as well within 128K tokens per request. Differences of one or two conflicts are within noise.
- **One request is simpler to run.** It needs no queries, no index and no partial reports to combine.

## Where to check

Raw outputs are in `bench/results/<results folder>/raw/<recording>/`, under `windows`, `retrieval` (tickets as queries) and `retrieval_blind` (generic queries). They are scored with `controltower/bench/score.py`. The code that ran these three baselines is no longer in `controltower/bench/conditions.py`, so `ct.py bench` can't rerun them.

## Pre-registration history

The `sqlite-platform` conflicts were sealed on December 17, 2026 at 14:46 UTC (`planted.json` SHA-256 `cafecc5871e95c95debaeaa65ecb014bc44bb9cfc393f4131ce654807e089166`). On December 18 a commit changed `planted.json` and `PREREGISTRATION.md`, including the written hypothesis. Both were restored the same day and match the seal. `runs/platform-off-1/meta.json` kept the edited file's hash until December 26, when the original was put back.
