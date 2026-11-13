### Added
- **The customer-instance module can run the extraction lane's Redis from your own registry.** Set
  `redis_image` to a digest-pinned reference (`<registry>/redis:7.4.12-alpine@sha256:<digest>`);
  left empty, the lane keeps `redis:7-alpine` from Docker Hub. An existing VM picks it up on its
  next recreate.
