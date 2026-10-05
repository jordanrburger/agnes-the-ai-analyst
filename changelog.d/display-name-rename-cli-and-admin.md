### Added
- **A display name can be changed from the CLI and from an admin's People page.**
  `agnes auth set-name "<name>"` renames your own account, and
  `agnes admin set-name <id|email> "<name>"` renames someone else's. An admin
  can also edit the name in place on a person's page under People, with the
  same pencil editor the profile page has.

### Changed
- **A blank display name is refused.** `PATCH /api/me/display-name` and
  `PATCH /api/users/{id}` now share one rule: surrounding whitespace is
  trimmed, and an empty name or one longer than 120 characters answers `422`
  with a plain-language reason. The admin endpoint used to store either as
  sent.
