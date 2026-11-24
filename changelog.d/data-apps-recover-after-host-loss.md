### Fixed

- A hosted app whose container disappeared, because the server running the apps was rebuilt or replaced, no longer stays failed until someone redeploys it. Its next visit starts it again, and apps already failed for this reason go back to sleep on the next idle sweep. An app that crashed is still shown as failed.
