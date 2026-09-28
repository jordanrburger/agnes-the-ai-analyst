### Fixed
- **Every HTML page answered 500 on a deployed instance after the brand-file
  change.** The bundled default brand and its schema lived under `config/`,
  which every compose file bind-mounts from the host over `/app/config` — an
  empty directory on a deployed VM — so the image's copy was invisible and
  `/login` failed with `brand file not found`. Both files now ship inside the
  app package (`app/brand_assets/`), and a missing bundled brand degrades to
  the stock look with an error in the log instead of failing the page.

### Internal
- The PR `docker-build` job now boots the built image with an empty
  `/app/config`, as a VM runs it, and runs `scripts/smoke-test.sh`; the release
  smoke-test mounts the same empty directory, and the smoke script checks that
  `/login` renders. A guard test rejects runtime code that reads a file from
  the repo's `config/` directory.
