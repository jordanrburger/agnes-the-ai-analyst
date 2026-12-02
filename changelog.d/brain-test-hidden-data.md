### Added
- **Hidden test data for the Brain.** The tables the Brain loop writes now carry the Brain Score run a row
  belongs to, and every reader of the Brain, and the telemetry export, skips such rows unless that run is bound,
  so a Brain test on a real instance is never seen by anyone but admins. Hidden test data is deleted 7 days
  after its run by the daily `brain-test-cleanup` job. Nothing writes test data yet; Brain Score stories that
  play conversations through the Brain come in a later release.
