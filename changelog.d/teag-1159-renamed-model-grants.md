### Fixed
- **A semantic model renamed onto a removed model's name no longer takes over its
  access.** When one source sync removed a model that had no upstream id and renamed
  another model to the removed model's name (or stored a model without an upstream id
  under the name an upstream-backed model had just left), the incoming model landed on
  the old row and inherited its grants and Data Package links. Those are now cleared
  when the row is reused by a different model.
