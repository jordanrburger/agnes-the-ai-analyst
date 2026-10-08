---
paths: ["docs/c4/**", "scripts/c4.py"]
---

# C4 model and code map

`docs/c4/` is the C4 model of Agnes and the map of its source; the full rules
are in [`docs/c4/README.md`](../../docs/c4/README.md). When you edit it:

- Every file under the `codeRoots` belongs to exactly one element through the
  globs in its `code` property; the most specific glob wins, and equally
  specific globs of two elements are an error. `*` stays in one segment, `**`
  crosses segments, `?` is one character; no character classes or braces.
- A component always has `code`; a container carries `code` only when it has
  no components; people and software systems never do.
- A relationship says what crosses the line; its technology is `in-process`
  (shared code the source's process runs), `job queue`, a store (`SQL`,
  `Redis`, `S3`, `File`, `DuckDB`, `git`) or a transport (`HTTP`, `HTTPS`,
  `WebSocket`, `SSE`, `stdio`, `Docker socket`).
- One statement per line, an identifier on every element, no double quotes
  inside strings, no comments; relationships live in
  `l3/<container>/relationships.dsl` or `model/relationships.dsl`, which are
  included after every definition.
- After every edit: `python3 scripts/c4.py generate`, then
  `python3 scripts/c4.py check`. Commit the DSL with `CODEMAP.md` and
  `DIAGRAMS.md`; re-render the SVGs with `scripts/dev/render_c4.sh` only when a
  figure view in `views/views.dsl` changes what it shows.
