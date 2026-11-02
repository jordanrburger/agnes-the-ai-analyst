### Fixed
- **A semantic model renamed to `new` no longer takes over another model's
  access.** When a source sync removed a model stored under `new` (or a
  `new-…` replacement) while renaming a different model to `new`, the renamed
  model could land on the removed model's row and inherit its grants and Data
  Package links. It now gets its own `new-<upstream id>` slug.
