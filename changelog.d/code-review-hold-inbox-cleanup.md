### Fixed
- **An Inbox "Live data held" item no longer outlives its version.** Deleting a
  version now closes its security-check hold item, and approving a version (by
  the automatic review or an admin) closes the hold items of older versions of
  the same artifact. A one-off migration closes such items left open on
  existing instances: holds of versions that no longer exist, and holds of
  versions older than an approved one.
