### Fixed
- **The workflow designer binds uploaded CSV, XLSX and Parquet files as tables.** It reads the Library folder and decides from each file's kind, so an agent step queries the files instead of searching them as text and finding nothing. Each agent step now gets only the tables its own task reads.
- **One decision, one click.** The designer puts a person's OK on the write itself. It no longer adds a separate step that asks the same person to approve the same change first.
- **Naming a workflow renames it.** "Name it …" now sets the title shown on the workflow's page and in lists. It uses the existing rename path, so only the owner or an Editor can rename.
- **The designer states documented behaviour instead of guessing.** Run now works on a scheduled workflow. Whether a budget is needed is what the readiness check reports.
