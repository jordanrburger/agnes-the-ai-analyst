### Fixed
- `agnes artifact share`, `GET /api/sharing/artifact/{id}` and MCP `artifact_share_get` no longer report `private` for an artifact every signed-in user can open: it is `workspace` whether or not groups are also granted, and the new `audience` field (`everyone`, `public_link` or null) says why. A public link is reported as such, never as workspace-wide.
