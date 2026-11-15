### Fixed
- **An instance running the extraction lane no longer raises a watchdog coordination alert after every
  reboot.** The VM startup now starts Redis before the app, so the app's startup subscriptions to the
  coordination backend succeed instead of failing once and staying off until the next restart.
