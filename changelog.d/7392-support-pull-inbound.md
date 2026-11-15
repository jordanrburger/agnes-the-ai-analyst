### Added
- **An instance the support tracker cannot reach can pull its changes instead of receiving them.** With
  the rollout switch `support_pull_inbound` on and `support.inbound` set to `pull` in `/admin/server-config`,
  the new `support-pull` job asks the tracker for changes every `support.pull_interval` seconds (default
  300) with the intake secret and applies them the way `POST /api/support/changes` does, so the mirror works
  both ways with no inbound route and no push secret. The cursor and the per-change results it owes the
  tracker are stored only after an answer is applied. The Support mirror card shows when changes were last
  pulled and the last error. Off by default; push stays the default mode.
