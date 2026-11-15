### Fixed
- **A newly created or replaced VM running the extraction lane no longer raises a watchdog coordination
  alert at first boot.** The VM startup now waits for Redis to be healthy before it starts the app, so the
  app's startup subscriptions to the coordination backend succeed instead of failing once and staying off
  until the next restart.
