### Fixed
- **Publishing a version from a `base_version` the artifact never had answers `404 not_found` again.**
  With `require_head` on (now the default) a base such as `0` or `-1` was refused with
  `409 base_not_head`, "was published meanwhile"; the base is now resolved before the head check on
  `POST /api/artifacts/{id}/versions`, `agnes artifact update` and MCP `artifact_update`, and the chat
  approval card names the missing version instead of a stale head.
