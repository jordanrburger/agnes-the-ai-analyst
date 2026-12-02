### Added
- **Brain Score: check how well Agnes answers, asked as real people.** Admins keep sets of
  questions in Brain with the answer they expect in plain words, per person whose access a run
  uses; Agnes says back what it will check. A run asks every question as every person, with that
  person's data access and admin powers off, read-only and in a fresh workspace, and grades the
  answer and how Agnes got there. The Brain Score page shows the score, a question × person grid,
  answers that changed since the last run, leaks on their own line, the cost, and a diagnosis for
  every miss that can be sent to Brain review, suggested for that one person (the admin who
  approves it can widen it). A run shows its price first, stops at its budget
  (the last answer can take it slightly over), and stops when you cancel it. Expected answers and
  answers are shown only to admins who may view as that person. `agnes brain-score` manages sets
  and runs (`run` exits 1 on a leak and 2 when the run did not finish); read-only MCP tools list
  sets and show and compare runs. The `brain_score` switch (on by default) turns it off; settings
  `brain_score.weights`, `default_budget_usd`, `parallel_attempts`, `attempt_timeout_s`. Postgres
  only.
