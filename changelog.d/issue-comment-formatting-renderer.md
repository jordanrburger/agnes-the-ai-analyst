### Added
- **A formatted reply from support now looks formatted in the issue thread.**
  The renderer behind `/me/issues` and `/admin/issues` learned headings,
  blockquotes, horizontal rules, strikethrough, task lists and tables, so a
  comment written in a support tracker no longer arrives as literal `## Steps`,
  `> quoted`, `~~struck~~` and rows of pipes. A heading collapses to one visual
  step whatever its level, a task-list box is a mark and never a control
  (ticking it here would reach nothing), and a table is wrapped in a horizontal
  scroller because the drawer is narrow. It still parses to an AST and builds
  every node with `createElement` — no HTML string anywhere on that page.

### Internal
- **The comment dialect is written down once**, in
  `docs/superpowers/specs/2026-09-21-issue-comment-formatting-design.md`, with
  a fixture per construct holding the renderer to its half. It had been defined
  twice implicitly, once by this parser and once by the emitter that produces
  the markdown, with nothing asserting they agreed.
