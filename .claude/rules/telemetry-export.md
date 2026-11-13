---
paths: ["src/ops_export/**", "migrations/versions/**", "connectors/internal/access.py", "app/user_docs/ops-export.md"]
---

# Telemetry export: ask before a column or table is exported
Instances push aggregates to the fleet telemetry project (`src/ops_export/`; the destination tables are
`src/agnes_fleet/ops_export_schema.py` in `keboola/agnes-fleet`, the rules `docs/runbooks/ops-export.md` there).
Adding a column to a view the export reads (an `ops_*` view in `migrations/versions/` and its `_ops_table` in
`connectors/internal/access.py`), changing what an exported column holds, or adding a table to
`src/ops_export/rows.py` decides what leaves an instance, so the person decides it, not the change.

- Ask first, with `AskUserQuestion`, whether the column or table goes to telemetry or stays on the instance. Name
  each column, what it holds, and whether it can single out a person. Do it for every column added to an already
  exported view and every new table, also when the feature is not about telemetry.
- Yes: a matching fleet PR adds it to `ops_export_schema.py` (a new column appended at the end of the table's
  tuple, never in the middle or in a key, and to the table the Agnes view feeds: check the name), and this PR names
  it and says the **Ops export tables** workflow must run on `main` after it merges. No: the PR description says the
  column stays out of the fleet schema.
- Never without an explicit yes: anything per person (an account, e-mail, user or person id, a hash of one), free
  text, prompts, tool arguments.
- An export change carries no rollout `Switch`.
- Unattended run (no `AskUserQuestion`): do not export; list the column in the final report as a decision left.

Full text: [`CONTRIBUTING.md`](../../CONTRIBUTING.md#telemetry-export--ask-before-a-column-or-table-is-exported).
