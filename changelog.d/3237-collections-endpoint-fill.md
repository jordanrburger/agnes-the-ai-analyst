### Changed
- **Setting an embeddings endpoint no longer replaces Collections vectors in place.** On an instance
  with built-in vectors, search and uploads keep the built-in model while the
  `corpus-chunks-embed` job fills the endpoint's vectors beside them from a saved position, then
  switch. Clearing the endpoint returns to the built-in vectors at once. Large instances: see
  Deployment, *Moving Collections to a model server*, before setting the endpoint.

### Fixed
- **The Collections embedding job no longer fails every run on a large table that uses an endpoint.**
  After the fill it looks only for chunks without a vector instead of reading the length of every
  stored one.
