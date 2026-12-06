### Added

- The workflow activation dialog now names the open runs that activating another version would end (live runs, test runs of the active version, and runs of another workflow waiting inside this one) with who started each, when, and what it waits for, says a waiting run ends at its next check or when someone answers, and lists runs with an unknown action outcome as staying open. `GET /api/workflows/{artifact_id}/readiness?impact=true` adds `activation_impact`.
