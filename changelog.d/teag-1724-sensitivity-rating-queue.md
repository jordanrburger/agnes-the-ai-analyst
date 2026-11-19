### Changed
- **Session sensitivity rates many sessions at once and saves progress on very long ones.** A rating run makes up to `session_analysis.sensitivity.concurrency` (default 8) provider calls at once, and a long session cut off by the run's budget or a failed chunk call keeps its rated part and continues on the next run.

### Fixed
- **The memory use judge sends a chat to its model only while the chat's whole content is checked for sensitivity.** With `session_sensitivity` on, an answer written after the chat's last rating is no longer sent.
