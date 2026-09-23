### Fixed
- **A rejected Initial Workspace Template (IWT) sync no longer leaves analyst
  onboarding broken.** `sync_template` validated the working tree only AFTER
  fetch+reset, with no rollback on rejection — a resync to a commit containing
  a reserved path (or missing `workspace/`) left the clone checked out at that
  invalid commit while `instance.yaml` still reported the last-good
  `last_commit_sha`. Every reader that trusts the on-disk clone
  (`GET /api/initial-workspace.zip`, the chat/kai sandbox) then started
  failing or serving the broken tree until an admin fixed the repo and synced
  again — worst case overnight, via the optional nightly auto-sync. A rejected
  sync now resets the working tree back to the commit it was serving before the
  attempt (or removes a first-ever invalid clone entirely), matching the
  unchanged `last_commit_sha` the admin still sees; the specific rejected path
  is still surfaced via the existing `last_error` / Sync-now-modal error.
- **`agnes update-workspace` no longer regresses Agnes's own hooks and CLI
  allow-rules.** Re-applying the template (`apply_update`) can overwrite
  `.claude/settings.json` with the template repo's own version — which,
  per the documented contract, does not carry Agnes's `SessionStart`/
  `SessionEnd` hooks or the `Bash(agnes:*)` / `Bash(agnes *)` permission
  allow-rules, since operators are told not to ship those. `agnes update`'s
  automatic convergence already re-asserts them right after its own
  template-merge step; the standalone `agnes update-workspace` command —
  documented as the interactive alternative for a routine re-apply — skipped
  that reassertion, so running it directly left the workspace with a stale
  `settings.json` (auto-mode pausing on Agnes CLI commands again) until the
  next `agnes update` silently repaired it. `update-workspace` now reasserts
  hooks/statusLine/managed commands immediately after applying the template,
  same as the full convergence.
