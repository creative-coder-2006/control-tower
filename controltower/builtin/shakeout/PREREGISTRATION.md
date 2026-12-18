# Pre-registration: shakeout

- planted.json SHA-256: `042625fcb3aa7625f77b9886c916e3994f832d05ee6a207a821f03f9ae03892e`
- sealed (UTC): 2026-12-16 14:54:25
- conflicts: 1

The planted conflicts, the matching rules (agents + key terms) and the
materialization patterns below were fixed before any benchmark request was sent.
Re-hash planted.json to check it has not changed since.

- **c1** (format_mismatch, agents A+B): A stores updated_at as epoch milliseconds; B compares it as an ISO-8601 string
