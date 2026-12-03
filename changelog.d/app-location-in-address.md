### Added
- **Where you are inside an embedded app now survives reload, Back and shared links.** An app can
  report its own plain address parameters (for example the close step it shows) with the
  `params` field of its `agnes:location` message. Agnes keeps them in the address of
  `/apps/view/{slug}` without adding history entries or reloading the app, and hands them back to the
  app's page when it opens, so a copied link lands on the same step instead of the first one.
