### Fixed
- **A newly created or replaced VM running the extraction lane no longer starts the app before Redis.** The VM
  startup now waits for Redis to be healthy before it starts the app, so the app's startup subscriptions to the
  coordination backend no longer fail at first boot and the watchdog no longer raises a coordination alert for it.
  If Redis cannot be pulled or does not become healthy, the boot continues with a warning and the app has to be
  restarted once Redis is up.
