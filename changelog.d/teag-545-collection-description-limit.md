### Fixed
- **A collection description is now limited to 2,000 characters.** Creating or
  editing a collection through the API, CLI or MCP with a longer description is
  refused with a validation error instead of being stored and filling the
  Library page above the file list. This matches the limit the edit form
  already applied.
