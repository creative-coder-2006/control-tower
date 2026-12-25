# Aborted: empty responses scored as empty answers

This first split-test run on `runs/docs-off-1` was stopped by hand. Six of its
first 49 requests (one each in full, per_agent, retrieval, retrieval_blind and
two windows) waited 6 to 10 minutes and then ended with no data at all: zero
prompt tokens, zero output. The client returned those as empty answers, so
their trials were scored as finding nothing. The client now treats an empty
stream as a failed request and retries it, and the benchmark was re-run from
scratch. The raw outputs here are kept as receipts; nothing in this folder
counts. (The one empty response in the sqlite-utils benchmark was in a trial
that had already been superseded; no run of agents or of the tower got one.)
