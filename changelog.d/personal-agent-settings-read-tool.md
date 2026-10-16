### Fixed

- Asking your artifact agent in chat what your digest time, time zone or
  other personal agent settings are no longer asks you to approve a change.
  Reading the settings and changing them are now two MCP tools:
  `personal_agent_settings` only reads, and `personal_agent_settings_update`
  makes a change, which chat still asks you to approve. Existing artifact
  agents whose instructions were never edited pick up the new instructions
  automatically.
