### Fixed
- **A skill or plugin your admin requires no longer says "Remove" where it cannot be removed.**
  In the Library, the note on its "Always on" state, and the `access.actions.remove.label`
  field that `GET /api/library`, `agnes library list --json`, `agnes library show --json` and
  the `library_list` / `library_show` MCP tools return, now read "Required by your admin",
  as a required data package already did. A skill or plugin you added yourself still says
  "Remove".
