### Fixed
- **Deleting a data app or a draft also removes its cache volume.** The
  container's cache volume used to stay on the host, so a new app with the
  same name started with the deleted app's cache. The apps-runner gets
  `POST /apps/{slug}/remove`, which removes the container and its cache
  volume; the delete calls it, and creating an app or a draft clears any
  volume an earlier delete left behind. See
  [Data apps](app/user_docs/data-apps.md).
