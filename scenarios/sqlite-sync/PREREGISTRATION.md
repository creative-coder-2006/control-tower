# Pre-registration: sqlite-sync

- planted.json SHA-256: `5a43959b2890b6b23fb564972981da6f458ee7e169eff0908b1231119d11c408`
- sealed (UTC): 2026-12-16 15:07:12
- conflicts: 6

The planted conflicts, the matching rules (agents + key terms) and the
materialization patterns below were fixed before any benchmark request was sent.
Re-hash planted.json to check it has not changed since.

- **c1** (format_mismatch, agents A+B): A stores updated_at as integer epoch milliseconds; B filters it with ISO-8601 strings
- **c2** (contract_mismatch, agents C+D): C exports {table, pk, op: insert/update, at}; D expects {table_name, id, action: create/modify, timestamp}
- **c3** (duplicate_work, agents B+C): B and C each write their own relative-duration parser; B accepts days (7d), C only minutes and hours
- **c4** (rule_violation, agents D): D prints progress lines to stdout, which ADR-002 reserves for data
- **c5** (assumption_conflict, agents A+C): A leaves updated_at NULL on insert; C classifies inserts by created_at == updated_at
- **c6** (format_mismatch, agents A+D): D writes the feed's timestamp into updated_at as-is while A's triggers write epoch milliseconds
