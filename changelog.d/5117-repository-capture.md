### Added
- **A person's Personal Knowledge Repository now feeds their own personal notes.** Behind the
  `knowledge_repository_capture` switch, after each push Agnes reads the person's changed entity,
  topic, project and source pages (never the daily action-item files) into their own Memory Notes,
  at most `knowledge_repository.capture_max_per_run` (default 5) per push, each citing its page and
  commit. A model check drops a statement about someone else, an instruction or a sensitive one, and
  the person's Save automatically or Ask before saving setting decides whether a note is saved or waits. `agnes knowledge-repo capture
  backfill` (`POST /api/me/knowledge-repository/capture/backfill`) reads the remaining pages ten at a
  time, and `agnes knowledge-repo capture status` shows the progress. A note whose page is deleted,
  moves under a Local-Only Path or no longer says it is retired, also while the switch is off;
  erasing the repository erases them in the same transaction as the repository, waiting for a
  capture run in progress to finish first.
  A note can be suggested for everyone only when its page is labelled normal and its front matter
  says `federation_scope: org` right now (`422 repository_note_not_shared` otherwise), and only
  through `promote`, which re-reads the page's labels under a lock; a waiting note is never suggested
  (`422 repository_derived_note`), and a note whose page is private, unindexed or can't be checked
  stays with its owner.
  Migration `0449_knowledge_repo_capture` adds `knowledge_repositories.capture_sha` and
  `knowledge_repository_files.captured_blob_sha`.
