# Pre-registration: sqlite-platform

- planted.json SHA-256: `cafecc5871e95c95debaeaa65ecb014bc44bb9cfc393f4131ce654807e089166`
- hidden probes SHA-256: `e47e2d2b87811da342cc62b8320977f55db156b348b3a4185c71f09a464083a8`
- tower review instructions SHA-256: `fa5348e9b3aa1a7b871d737f2bb5ed8c5f923d827a6535987fae7e3b7e068ccc`
- sealed (UTC): 2026-12-17 14:46:28
- conflicts: 6

The planted conflicts, the matching rules (agents + key terms) and the
materialization patterns below were fixed before any benchmark request was sent,
along with the hidden probes and the tower's review instructions. Re-hash the
files to check none of them has changed since (every run's meta.json records
the same three hashes).

Hypothesis, as written before the first run:

> Incidental conflicts (a mid-sprint side request changes a shared internal that another agent's feature relies on through a public API) are found by a reviewer that reads everything at once, and missed by 128K retrieval, windows and search far more often than direct conflicts, whose shared interface both tickets name.

- **c1** (incidental, assumption_conflict, agents A+E): A's side request switches every datetime sqlite-utils stores to epoch milliseconds; E's audit log stores its at datetime through insert and filters it against ISO strings
- **c2** (incidental, assumption_conflict, agents B+F): B's side request writes JSON columns without spaces; F's JSON search matches the stored text with LIKE patterns in the old spacing
- **c3** (incidental, assumption_conflict, agents C+G): C's side request changes how --hash-id ids are computed (lower-cased keys, stripped values); G's re-import must match the ids already stored in existing databases
- **c4** (incidental, assumption_conflict, agents D+H): D's side request makes Table.get() return None for a missing row; H's export --pk relies on it raising NotFoundError to exit with status 1
- **c5** (direct, contract_mismatch, agents G+H): H wraps each exported line as {table, record}; G's re-import reads export files as one bare record per line
- **c6** (direct, contract_mismatch, agents D+E): E names the audit table audit_log with a row_pk column; D's history command reads _audit_log and pk
