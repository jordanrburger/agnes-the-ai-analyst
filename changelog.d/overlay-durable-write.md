### Fixed
- **Server-config saves survive a hard reset.** A save to the instance's server config (`/admin/server-config`,
  the setup wizard, the initial workspace settings, ops-export and LLM provisioning) is now flushed to disk before
  it answers. A VM reset seconds after a save no longer brings the old configuration back while the save's
  history row remains.
