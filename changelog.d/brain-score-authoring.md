### Added
- **Brain Score: sets of questions with the answer each person should get.** Admins keep Brain
  Score sets of questions, the answer they expect in plain words per person whose access a run
  will use, and Agnes says back what it will check. Sets, questions and personas are managed
  over `/api/admin/brain-score` and `agnes brain-score sets|questions|personas`; running a set
  follows in a later change. The `brain_score` switch (on by default) turns it off; settings
  `brain_score.weights`, `default_budget_usd`, `parallel_attempts`, `attempt_timeout_s`.
  Postgres only.
