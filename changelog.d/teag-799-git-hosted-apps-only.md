### Fixed
- **A linked, external-repository or draft data app no longer serves an old
  app's code over git.** `/data-apps.git/<slug>` now answers 404 for every
  app whose repository Agnes does not host, so a repository left on disk by a
  delete on an older build is never cloned by the viewers of a later app that
  reuses its slug.
