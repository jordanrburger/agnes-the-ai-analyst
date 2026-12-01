### Fixed
- **App screenshots are taken on instances without data-app file storage.** App screenshots are now
  stored in the artifacts object store (under `data-app-screenshots/`, outside the folders the artifact
  cleanup sweeps) instead of the data-app file storage, which most instances do not configure, so app
  cards get their screenshot wherever artifact pictures work.
