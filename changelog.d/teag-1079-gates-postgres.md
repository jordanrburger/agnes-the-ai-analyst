### Internal
- The frontend gates now run on a Postgres-backed server, so the 40 pages they skipped as
  Postgres-only (Artifacts, artifact detail and Ask, the wallet, decisions, Improvement, the inbox,
  issue reports, certified queries, the metric catalog, workflows, chat channels and the rest) get
  their structural, accessibility and pixel gates in CI. `web/gates/serve.sh` boots the bundled
  `pixeltable-pgserver` Postgres (or `AGNES_GATES_PG_URL`), recreates a per-port database on every
  start, and turns on Artifacts with the `local` object store and the switches those pages sit
  behind. See `docs/frontend-gates.md` → *Running locally*.
