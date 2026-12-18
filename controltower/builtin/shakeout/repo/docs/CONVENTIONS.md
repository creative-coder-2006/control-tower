# Team conventions

1. Every timestamp is an ISO-8601 UTC string with a trailing `Z`, for example
   `2026-12-16T09:30:00Z`. Create them with `tinynotes.store.utc_now_iso()`.
2. The CLI prints data to stdout. Progress and warnings go to stderr.
3. Every new command or store method needs a test in `tests/`.
