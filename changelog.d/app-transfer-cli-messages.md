### Fixed
- **`agnes admin apps transfer` explains why a transfer was refused.** When the
  new owner already owns the app, the app is busy, the address is not an active
  person, the app is linked or the slug is a draft, the command now prints one
  sentence saying what to do instead of `Error (409): already_owner`.
