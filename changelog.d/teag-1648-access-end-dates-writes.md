### Added
- **Artifact access end dates can be set through the API.** The sharing PUT takes
  `users[].ends_at` and `group_ends_at` (a group id, or `everyone`), the
  visibility PUT takes `ends_at` for the public link, and the settings PATCH
  takes `everyone_ends_at`. A date is an ISO 8601 instant with an offset in the
  future; omitted keeps it, `null` removes it. Extending or removing a date
  faces the same checks as adding that share (`group_not_shareable`,
  `audience_exceeded`), an Editor cannot change the Everyone audience while it
  has a date, and every change is in the audit row of the write; an ended date
  is recorded once as `artifact.access.ended`. A CLI, MCP and web surface
  follow. Existing shares have no date, so nothing changes for them.
