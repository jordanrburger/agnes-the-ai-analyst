### Changed
- **Session sensitivity rates many sessions at once and saves progress on very long ones.** A rating run makes up to `session_analysis.sensitivity.concurrency` (default 8) provider calls at once, and a long session cut off by the run's budget or a failed chunk call keeps its rated part and continues on the next run.
