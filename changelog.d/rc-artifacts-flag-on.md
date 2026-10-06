### Internal
- **The release regression suite follows the instance's Artifacts flag.**
  `tests/remote` reads the flag from `/api/admin/server-config`. With it off,
  the flag-off guards run, now including unattended tool approvals. With it
  on, new tests cover the MCP tools, the stack plugin, the API routes and
  pages, the chat menu and tool approvals, creating, renaming, versioning,
  reading, trashing and purging an artifact, Reader access through a direct
  grant, and rendering on the reader host.
- **The run cleanup no longer stops on an instance with Artifacts off.**
  `python -m tests.remote._purge` treats the design-systems listing's
  `404 artifacts_disabled` as an absent kind and purges the rest, instead of
  refusing to delete anything.
