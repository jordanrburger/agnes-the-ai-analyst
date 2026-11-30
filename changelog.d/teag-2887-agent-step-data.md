### Added
- **An agent step in a workflow reads Agnes data itself.** Name the tables (a file uploaded in the Library
  included) and collections the agent may use, under **Agnes data** in the step panel or as the step's `data`,
  and the agent writes its own read-only queries against only those, as the workflow's owner, and searches and
  reads only those collections, instead of a fixed query whose whole result is pasted into its input. Each step
  may run 20 queries and read 5,000 rows by default (**Queries** and **Rows**, `budget.queries` and
  `budget.rows`); the tables are pinned at activation and acknowledged per destination like a fixed query's, and
  the run page lists every query the agent ran under **Data the agent read**. Not in service workflows yet.
  See [Data for workflow agents](/documentation/workflow-data).
