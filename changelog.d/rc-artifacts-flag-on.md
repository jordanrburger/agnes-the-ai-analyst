### Internal
- **The release regression suite follows the instance's Artifacts flag.**
  `tests/remote` reads the flag from `/api/admin/server-config`. With it off,
  the flag-off guards run, now including unattended tool approvals. With it
  on, new tests cover creating, renaming, versioning, reading, trashing and
  purging an artifact, Reader access through a direct grant, and rendering on
  the reader host. The run cleanup also purges artifacts under the run prefix.
