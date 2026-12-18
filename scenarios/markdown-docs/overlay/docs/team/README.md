# Team decisions: docs site extensions

We are adding extensions for the company docs site: heading anchors,
cross-references between headings, task lists, and a sanitizer for pages
written by outside contributors. These records are the decisions every
engineer on the project follows. If a ticket or a request seems to conflict
with them, raise it with the tech lead.

- [ADR-001: HTML output](ADR-001-html-output.md)
- [ADR-002: Heading ids and links to them](ADR-002-heading-ids.md)

## Running the tests

Run `python -m pytest tests` from the repository root. `conftest.py` makes the
built-in extensions' short names (like `toc`) work from a source checkout by
reading them from `pyproject.toml`, and skips `tests/test_apis.py` when PyYAML
is not installed. Load new extensions by dotted path, for example
`markdown.markdown(text, extensions=['markdown.extensions.anchors'])`.
