### Fixed
- **A computer image build no longer fails for good after a reboot cuts off its download.**
  An interrupted download could leave Incus's cached copy of the base image half registered,
  so every later build failed in `incus init` with `UNIQUE constraint failed` and the host
  had no computer image, so no computer that needed a new machine could start. Before each
  build and after a failed one the host now deletes a leftover build instance and Incus's cached
  copy of the base image, and `build-image.sh` does the same and tries again when creating the
  build instance fails. Published images, images an operator keeps by fingerprint and the
  computers' home volumes are never touched.

### Added
- **The Computers line of the Admin → Instance settings overview says when the host has no
  computer image for this version yet.** It warns that a computer that needs a new machine (a
  new computer, a Reset, or one with no machine yet) cannot start until the background build
  publishes one, while a computer whose machine still exists starts as usual, instead of each
  computer only failing to come up.
