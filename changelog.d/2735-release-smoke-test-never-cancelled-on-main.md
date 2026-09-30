### Fixed

- A published `:stable`/`:rapid` image can no longer skip the post-publish smoke-test gate: every push to `main` now runs its release workflow to completion instead of being cancelled by the next merge (which left the smoke-test cancelled and the auto-rollback skipped). Feature branches still cancel superseded runs.
