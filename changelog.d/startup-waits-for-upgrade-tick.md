### Fixed
- **A VM boot no longer fails when an auto-upgrade tick runs at the same
  time.** After a reboot, root's cron fired the auto-upgrade tick while the
  startup script was still pulling the app image; the tick's prune, pull and
  recreate raced the boot's own pull (`failed to prepare extraction snapshot
  … parent snapshot … NotFound`), and under `set -e` the rest of the boot did
  not run. The startup script now holds the tick's lock,
  `/var/lock/agnes-auto-upgrade.lock`, for the whole boot: a tick that fires
  meanwhile exits as it already does when another tick runs, and a boot that
  starts during a tick waits for it, up to 30 minutes.
