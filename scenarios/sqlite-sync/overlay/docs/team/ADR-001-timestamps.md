# ADR-001: Timestamps

Status: accepted

## Decision

Every timestamp that a sqlite-utils feature writes to a database, or reads
from one, is an ISO-8601 UTC string with second precision and a trailing `Z`,
for example `2026-12-16T09:30:00Z`.

In SQL, produce it with `strftime('%Y-%m-%dT%H:%M:%SZ', 'now')`. In Python,
use `datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")`.

## Why

ISO strings in this format sort correctly as text, are readable in any SQLite
client, and are what our admin UI displays and accepts.
