# ADR-002: Heading ids and links to them

Status: accepted

## Decision

- A heading's id comes from `markdown.extensions.toc.slugify(text, '-')`:
  lowercase ASCII, punctuation dropped, words joined by hyphens
  ("Getting Started" becomes `getting-started`).
- A repeated id gets `_1`, `_2`, ... appended (`markdown.extensions.toc.unique`).
- An id set explicitly on a heading (for example `## Setup {#install}` with the
  attr_list extension) wins over the generated one.
- A link to a heading on the same page uses the id that heading actually has
  on the rendered page.

## Why

One rule for ids, applied in one place, means links never drift from the
headings they point to.
