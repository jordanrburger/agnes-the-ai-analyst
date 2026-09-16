### Fixed
- **`:standard` keeps moving with `:daily` for instances already pinned to it.**
  `promote-daily.yml` re-points both tags on every run and on a `source_tag`
  rollback, in GHCR and in the Artifact Registry mirror, as carbon copies of
  the promoted build, and verifies each one before reporting success. The
  weekly prune protects `:standard` again. Pin `daily` for anything new. See
  `docs/RELEASING.md`.
