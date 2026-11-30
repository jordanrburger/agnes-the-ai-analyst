### Fixed
- **A hosted app stopped by a host or Docker restart starts again on its next visit instead of staying failed.** The
  app goes to sleep, so its next visit starts it and its scheduled jobs keep running; an app already shown as failed
  for this reason goes back to sleep. An app that crashed or ran out of memory is still shown as failed.
