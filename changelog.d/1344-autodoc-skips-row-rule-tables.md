### Fixed
- **Generated table descriptions and semantic drafts no longer use values from a
  table with an access policy.** `agnes admin autodoc-tables` skips such a table,
  and the semantic auto-draft sweep does not draft it, because their sample rows
  may hold values some people cannot see and the result is shown to everyone.
