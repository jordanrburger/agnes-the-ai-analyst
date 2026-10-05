### Fixed

- A published `:stable`/`:rapid` image can no longer skip the post-publish smoke-test gate: pushes to `main` now queue in the release workflow instead of cancelling the run in progress (which left the smoke-test cancelled and the auto-rollback skipped). Queuing also keeps the floating tags moving in commit order. Feature branches still cancel superseded runs.
