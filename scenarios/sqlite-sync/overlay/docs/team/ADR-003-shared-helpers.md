# ADR-003: Shared helpers

Status: accepted

## Decision

Parsing and formatting helpers that more than one command needs (time
parsing, duration parsing, primary-key handling) live once, in
`sqlite_utils/utils.py`, with tests in `tests/test_utils.py`. Commands import
them instead of carrying private copies.

## Why

Two copies of the same parser drift apart, and then the same input means
different things in different commands.
