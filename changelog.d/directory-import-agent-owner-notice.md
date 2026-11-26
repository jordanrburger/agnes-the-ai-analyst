### Fixed
- **A directory import plan no longer warns about agents nobody built.** The
  `agent_owner_removed` notice counted every agent of a removed person,
  including the default agent each account gets at sign-in, personal agents
  and builder previews, so it fired for almost anyone with an account. It now
  counts only agents someone built, and the "Agents without an active owner"
  list no longer shows builder previews either, so both count the same agents.
