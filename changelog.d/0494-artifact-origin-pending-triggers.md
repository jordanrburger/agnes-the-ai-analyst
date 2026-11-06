### Fixed
- **An instance upgrading across the artifact home-page and artifact-origin
  migrations in one step starts again.** The `0494_artifact_origin` migration
  now adds its check constraint before backfilling `origin`, so Postgres no
  longer refuses the `ALTER TABLE` with "pending trigger events" when the
  same upgrade already rewrote `artifacts`.
