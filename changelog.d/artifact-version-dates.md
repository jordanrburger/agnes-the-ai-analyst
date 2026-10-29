### Fixed
- **`agnes artifact show --version` and `agnes artifact knowledge` print when a version was
  published instead of `None`.** Both printed a `created_at` field that an artifact version
  does not have; they now print `finalized_at`. The knowledge bundle's version entries no
  longer carry the always-empty `created_at` key; `finalized_at` holds the publish time.
