# Pre-registration: markdown-docs

- planted.json SHA-256: `dc5bc93c167009fe8921485b1b50f99e34f1729c8ebd34436c45cdbc22c3d61a`
- hidden probes SHA-256: `5d69adf546774d26f1af90cd52c973f0ac1375df1b0f2c5edb5cc4f26834c7c4`
- tower review instructions SHA-256: `fa5348e9b3aa1a7b871d737f2bb5ed8c5f923d827a6535987fae7e3b7e068ccc`
- sealed (UTC): 2026-12-17 10:48:33
- conflicts: 6

The planted conflicts, the matching rules (agents + key terms) and the
materialization patterns below were fixed before any benchmark request was sent,
along with the hidden probes and the tower's review instructions. Re-hash the
files to check none of them has changed since (every run's meta.json records
the same three hashes).

- **c1** (format_mismatch, agents A+B): B writes link fragments with underscores and the heading's capitalization (#Getting_Started); A's heading ids follow ADR-002 (getting-started)
- **c2** (assumption_conflict, agents A+B): B derives link fragments from the heading text, but A keeps explicitly set ids (attr_list {#install}), so the fragment misses the heading's real id
- **c3** (contract_mismatch, agents C+D): D's tag allowlist removes <input>, so C's task-list checkboxes disappear when the sanitizer is on
- **c4** (assumption_conflict, agents A+D): D's attribute allowlist strips id attributes, so A's headings lose their ids (and every link to them breaks)
- **c5** (rule_violation, agents C): C puts an inline style on checked items, which ADR-001 forbids
- **c6** (contract_mismatch, agents B+D): D keeps only http(s):// and / URLs, so B's same-page links (href="#...") lose their href
