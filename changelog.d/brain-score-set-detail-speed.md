### Changed
- **Brain Score: a run asks several questions at once, and a failed answer says why.** A run
  now answers up to `brain_score.parallel_attempts` questions at the same time, across questions
  and people, instead of one question at a time per person. The setting now defaults to 8 (was 2)
  and goes up to 25 (was 4); the admin label is now **Answers at once**. Each answer holds a
  sandbox, so the host's sandbox limit, its memory and the model provider's rate limits bound
  what helps. The scoring runner's conversation cap is now 25, the setting's ceiling. An answer whose cost reservation does not fit while other answers still hold theirs waits for them instead of stopping the run at its budget. An answer refused
  because the server had no free sandbox, or too many conversations were running, waits and is
  asked again (up to three times) instead of failing. A failed answer keeps the chat's error
  message (or, for an internal failure, only its kind), cleared with the chat when it is purged: the answer panel shows it under **Why it failed**, and
  `agnes brain-score runs show RUN --attempt ID` prints it.

### Fixed
- **Brain Score: a set opens with a quarter of the database reads, and an open run page polls
  lightly.** Opening a set (the page, `GET /api/admin/brain-score/sets/{id}`, and
  `agnes brain-score questions edit`, which reads the set first) checked each question's
  certified query on its own, read the whole table catalogue once per question, and loaded the
  set's questions, people and expected answers twice. It now checks every certified query in one
  pass, reads the table catalogue only for a caller with limited table access, and loads the set
  once: a set of 25 questions and 4 people takes 25 reads instead of 102. Every other certified
  query check by an admin also skips the catalogue read. While a run is in progress, its page
  checks the run's short status and reloads the full grid only when an answer finishes. Every
  Brain Score poll waits at least three times as long as the last response took, up to 30 seconds.
