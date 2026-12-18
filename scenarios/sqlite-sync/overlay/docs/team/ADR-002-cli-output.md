# ADR-002: CLI output

Status: accepted

## Decision

New commands write only their data (rows, JSON, CSV) to standard output.
Progress lines, counts, summaries and warnings go to standard error, with
`click.echo(..., err=True)`.

## Why

Our sync jobs pipe one command into another (`sqlite-utils changes ... |
sqlite-utils apply-changes ...`). Anything other than data on stdout corrupts
the stream.
