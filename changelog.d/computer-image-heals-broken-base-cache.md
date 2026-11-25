### Fixed
- **A computer image build no longer fails for good after a reboot cuts off its download.**
  An interrupted download could leave Incus's cached copy of the base image half registered,
  so every later build failed in `incus init` with `UNIQUE constraint failed` and the host
  had no computer image, which stopped every computer from starting. The host now deletes a
  leftover build instance and the images no alias names before each build and after a failed
  one, and `build-image.sh` does the same and tries again when creating the build instance
  fails. Published images and the computers' home volumes are never touched.

### Added
- **The Computers line of the Admin → Instance settings overview says when the host has no
  computer image for this version yet.** It warns that computers cannot start until the
  background build publishes one, instead of each computer only failing to come up.
