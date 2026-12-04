### Added
- **A Brain Score set can carry a story.** Admins give a set a story from the command line (`agnes brain-score
  story set|show|remove`, `PUT|GET|DELETE /api/admin/brain-score/sets/{set_id}/story`): chats the set's people
  say and Brain steps between them, with checks after each step. The story is stored and validated; runs start
  playing it in a later release. `agnes brain-score runs purge-test-data RUN`
  (`DELETE /api/admin/brain-score/runs/{run_id}/test-data`) deletes a run's hidden test data at once.
