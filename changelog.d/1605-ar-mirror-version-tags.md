### Internal
- A `vX.Y.Z` version-tag build also pushes `:vX.Y.Z` into the Artifact
  Registry mirror when it is configured, and refuses the tag when the image
  already exists in either registry. `rollback.yml` gains `mark_only`, which
  writes a build's `deprecated-*` marker into GHCR and the mirror without
  re-pointing anything.
