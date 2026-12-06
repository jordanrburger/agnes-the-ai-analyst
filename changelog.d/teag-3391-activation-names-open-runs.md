### Added

- The workflow activation dialog now names the live runs of the active version that are still open and what each waits for, says activating ends them without counting toward pausing, and says nothing about runs when none is open. `GET /api/workflows/{artifact_id}/runs?waits_for=true` adds `waits_for` to each open run.
