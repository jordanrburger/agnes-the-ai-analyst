### Fixed
- **A rejected Initial Workspace Template (IWT) sync no longer leaves analyst
  onboarding broken.** `sync_template` used to validate the working tree only
  AFTER `fetch` + `reset --hard`, with no rollback on rejection — a resync to
  a commit containing a reserved path (or missing `workspace/`) left the
  clone checked out at that invalid commit while `instance.yaml` still
  reported the last-good `last_commit_sha`. Every reader that trusts the
  on-disk clone (`GET /api/initial-workspace.zip`, the chat/kai sandbox) then
  started failing or serving the broken tree until an admin fixed the repo
  and synced again — worst case overnight, via the optional nightly
  auto-sync. A candidate commit is now validated in a throwaway staging
  extraction BEFORE the live working tree (or, on a first-ever sync,
  `target` itself) is touched at all, so a rejected commit never becomes
  visible on disk to any reader — not merely rolled back after a transient
  exposure window. The specific rejected path is still surfaced via the
  existing `last_error` / Sync-now-modal error.
- **A repointed IWT/marketplace-style template URL could silently keep
  syncing the OLD repo.** `sync_template`'s best-effort remote repoint
  (`git remote set-url origin <url>`) can silently no-op (a stale
  `.git/config.lock`, a read-only config, a missing `origin`) — previously
  nothing then stopped the following `git fetch origin <ref>` from pulling
  from whatever origin was actually still configured, reporting success
  under the NEW url's metadata while serving old content from a different
  repo. Now verified before fetching (mirrors the same hardening
  `src/marketplace.py`'s sync already carries): a mismatch raises instead of
  proceeding, with any credential a legacy remote URL might still carry
  stripped from that error before it can reach `last_error` or an audit
  record.
- **A resync could leave a stray file at a reserved path behind forever, or
  500 with no recorded error on a hostile symlink.** `reset --hard` only
  reconciles tracked paths against the new commit, so an untracked file
  already sitting in the clone (however it got there) — including a
  gitignored one, which a plain `git clean -fd` also leaves alone — survived
  every subsequent resync unnoticed. A resync now also runs `git clean
  -ffdx` (also sweeping ignored files and untracked nested repositories),
  as a hygiene pass on the still-valid checkout *before* touching the
  candidate commit at all — a clean failure now leaves the checkout exactly
  where it already was, rather than reporting a failed sync with `HEAD`
  already moved. Separately, a commit tracking a symlink whose target
  resolves outside the validation sandbox now surfaces as the same typed
  rejection every other unsafe path produces, rather than an unhandled
  extraction error.
- **`agnes update-workspace` no longer regresses Agnes's own hooks and CLI
  allow-rules.** Re-applying the template (`apply_update`) can overwrite
  `.claude/settings.json` with the template repo's own version — which,
  per the documented contract, does not carry Agnes's `SessionStart`/
  `SessionEnd` hooks or the `Bash(agnes:*)` / `Bash(agnes *)` permission
  allow-rules, since operators are told not to ship those. `agnes update`'s
  automatic convergence already re-asserts them right after its own
  template-merge step, unconditionally; the standalone `agnes
  update-workspace` command — documented as the interactive alternative for
  a routine re-apply — skipped that reassertion entirely, and skipped it
  even when the template itself had nothing to update, so a workspace whose
  hooks were stripped or never installed by some other means stayed broken
  no matter how many times the advertised repair command ran. Fixed to
  reassert hooks/statusLine/managed commands unconditionally after every
  invocation, same as the full convergence.
