### Changed
- `infra-v*` tags now point at a commit holding only the `customer-instance`
  Terraform module, so consumers can add `&depth=1` to their module source and
  fetch ~600 KB instead of cloning the whole repository (11 s against 148 s).
  The module keeps its path inside the published tree, so existing pins resolve
  unchanged and adopting the flag is optional and per-repo.

### Added
- `scripts/release-infra-module.sh` and the **Release infra module** workflow
  publish those tags; they replace the hand-written `git tag infra-vX.Y.Z`
  step in `docs/RELEASING.md`.
