### Fixed
- **A design system can no longer be created or forked with the slug
  `resolve`.** `GET /api/design-systems/resolve` is the resolver route, so a
  design system with that slug could not be read by slug through the API,
  `agnes design-system show` or a Systems tab link. Create and fork now answer
  `422 slug_reserved` for any slug that is a fixed path segment of
  `/api/design-systems/`.
