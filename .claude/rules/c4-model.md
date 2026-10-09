---
paths: ["docs/c4/**", "scripts/c4.py"]
---

# C4 model

`docs/c4/` is the C4 model of Agnes; the full rules are in
[`docs/c4/README.md`](../../docs/c4/README.md). It describes the architecture,
not the files: no element lists source files. When you edit it:

- A relationship says what crosses the line; its technology is `in-process`
  (shared code the source's process runs), `job queue`, a store (`SQL`,
  `Redis`, `S3`, `File`, `DuckDB`, `git`) or a transport (`HTTP`, `HTTPS`,
  `WebSocket`, `SSE`, `stdio`, `Docker socket`).
- One statement per line, an identifier of letters, digits, `_` and `-` on
  every element, no double quotes inside strings, no comments; relationships
  live in `l3/<container>/relationships.dsl` or `model/relationships.dsl`,
  which are included after every definition.
- After every edit: `python3 scripts/c4.py generate`, then
  `python3 scripts/c4.py check`. Commit the DSL with `MODEL.md` and
  `DIAGRAMS.md`; re-render the SVGs with `scripts/dev/render_c4.sh` only when a
  figure view in `views/views.dsl` changes what it shows.
