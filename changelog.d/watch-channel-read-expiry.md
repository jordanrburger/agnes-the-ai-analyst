### Added
- **Owners and Editors can get Read and Expiry events through a saved watch
  channel** instead of adding a per-artifact webhook with the same URL to every
  artifact. The watch dialog offers Read and Expiry only on artifacts you can
  manage, and both are checked again before every delivery: someone whose
  Editor role is removed stops getting them, and a reader never does. A URL
  channel gets an expiry reminder with the owner webhook's body and an agent
  channel runs its agent once with it; reads arrive in the channel's digest.
  `agnes artifact watch add --events` and the MCP `artifact_watch_add` tool
  take `read` and `expiry` under the same rule. Behind the rollout switch
  `artifact_watch_manager_events` (off by default).
