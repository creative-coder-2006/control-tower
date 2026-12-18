# Superseded trials

Kept as receipts. None of these count in `../summary.json` or `../RESULTS.md`.

## 1-char-sized (complete: 18 trials)

The first run of the `windows` and `retrieval` conditions sized its budgets in
characters, at the run's average characters per token. The agents' activity
log tokenizes far more densely than the code (about 1.9 characters per token
against 3.4), so the windows over the log held 170,334 to 205,723 tokens
instead of 128K: more context than the baseline was meant to get. Retrieval
stayed under budget (106-110K). Results there: windows 44/45, retrieval 40/45.

## 2-profile-sized (stopped early: 14 trials)

The second run counted budgets with a density profile measured in ~100K-token
stretches (`controltower/bench/density.py`). It was still too coarse: one
window measured 140,633 tokens, and retrieval requests came in at 98-110K,
under their budget, because BM25 picks the prose-heavy parts of the log,
which tokenize better than the stretch average. The run was stopped.

## What replaced them

Every baseline request is now fitted by measurement: Savant's own count of
the assembled request decides where a window ends and how many retrieved
chunks fit, at most 122,000 prompt tokens (a 128K model also needs room to
answer). The fitted window boundaries are cached in `runs/<run>/windows_fit.json`.
