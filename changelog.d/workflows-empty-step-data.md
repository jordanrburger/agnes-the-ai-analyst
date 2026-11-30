### Fixed
- **An agent step that finds nothing in its data no longer lets the run go on as if it had data.** When none of the
  step's searches, queries or file reads returns anything, the step fails with the reason in words (how many searches
  found no passages and how many queries returned no rows) and the run ends before any later step writes.
- **Readiness flags a collection that holds only tables.** A collection binding whose files are all CSV, XLSX, Parquet
  or similar is red, "These files are tables; bind them as tables", and names the tables to list under the agent
  step's data instead.
- **A workflow that cannot spend money no longer needs a dollar cap.** Readiness and activation ask for `budget.usd`
  only when a step can spend money: an agent step, an agent approver, a phone call or a nested workflow.
