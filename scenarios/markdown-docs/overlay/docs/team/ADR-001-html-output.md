# ADR-001: HTML output

Status: accepted

## Decision

- Extensions build their output as ElementTree elements
  (`xml.etree.ElementTree`, as the built-in extensions do), not as raw HTML
  strings, so that later processors can see and change them.
- No inline `style` attributes and no scripts in anything an extension
  outputs. Presentation belongs in the site stylesheet.
- Every CSS class an extension adds starts with `md-` (for example `md-task`).

## Why

The docs site's content security policy blocks inline styles and scripts, and
the `md-` prefix keeps our classes apart from the theme's.
