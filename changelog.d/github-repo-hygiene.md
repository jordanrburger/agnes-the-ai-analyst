### Internal
- **Repository housekeeping runs itself.** A weekly branch sweep deletes the
  branch of a PR merged or closed more than 7 days ago and any branch with no
  PR whose last commit is older than 30 days (never one with an open PR; each
  deletion is logged with its SHA). A daily job labels a PR `stale` after 14
  idle days and closes it 7 days later unless it is updated or labelled
  `pinned`. Dependabot now uses the `uv` ecosystem, so it updates `uv.lock`
  (the `pip` ecosystem never did), waits 7 days before proposing a freshly
  published version, and groups minor/patch bumps into one PR.
