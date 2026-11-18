### Fixed
- **An Editor who tries to lock or unlock an artifact's look is told why.**
  `agnes artifact lock` and the `artifact_lock` MCP tool now say "Only the
  artifact's owner can lock or unlock its look." with a hint to ask the
  owner, instead of a bare `insufficient_level`. The other owner-only
  artifact actions (visibility, password, link rotation, permanent delete)
  now say "Only the artifact's owner can do this."
- **`agnes artifact share` confirms with role names.** After a grant the
  command lists each group and person with Reader, Commenter or Editor
  instead of echoing the raw `levels` and `users` data with the internal
  level names. `--json` output is unchanged.
