### Added
- **A "What's new" page shows what changed in the build you're running.**
  `/whats-new` reads the changelog bundled in the image: each change shows its
  lead sentence with the detail one click away, a release lists its first 15
  changes with the rest behind "Show more", internal changes are hidden, and
  breaking or removed changes carry a label. Changes the build carries since
  the last numbered release (its pending `changelog.d/` fragments) open the
  page as "This build". Reached from the version in the page footer, the
  account menu and the command palette; when the admin news surface is on,
  the published news is pinned on top.
