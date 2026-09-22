### Changed
- `infra-v*` tags now point at a commit holding only `infra/modules`, so
  consumers can add `&depth=1` to their module source and fetch ~660 KB instead
  of cloning the whole repository (11 s against 148 s). Every module keeps its
  path inside the published tree — `customer-instance` and `cloud-pg` ship
  together, as `cloud-pg`'s README requires — so existing pins resolve
  unchanged and adopting the flag is optional and per-repo.
- `propagate-infra-tag.yml` accepts a `workflow_dispatch` naming the tag. A tag
  whose tree holds only the modules has no `.github/workflows` to start a push
  run from, so propagation is now asked for by name rather than assumed.

### Added
- `scripts/release-infra-module.sh` and the **Release infra module** workflow
  publish those tags; they replace the hand-written `git tag infra-vX.Y.Z`
  step in `docs/RELEASING.md`.
