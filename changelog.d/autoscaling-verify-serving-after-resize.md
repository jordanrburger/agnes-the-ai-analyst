### Fixed
- **A hosted app that does not start after an automatic resize is rolled back.**
  After resizing an app the autoscaling agent now waits for the app itself to
  answer, not only for its container to run, and returns the app to its
  previous size when it does not. The decision is recorded as not applied with
  the reason `app_not_serving`.
