### Added
- **Admins choose the highest approval level people may pick for their agents.** The new
  admin server-config setting *Most agents may do without asking* (`features.approval_level_limit`:
  `ask`, `except_critical` or `everything`) holds every person's approval level, including each
  per-agent override, to that limit. Settings, the agent builder and the compact agent panel offer
  only the allowed levels, and the API, the CLI and `agent_settings_update` refuse a higher one.
  A level someone chose above the limit stays stored and applies again when the limit is raised.
  See [How much agents may do without asking](/documentation/agent-approvals).

### Changed
- **Everything is now opt-in per instance.** The limit defaults to *Everything except critical*,
  so on an instance with `approval_levels` on, people who chose *Everything* get *Everything
  except critical* until an admin sets the limit to `everything`.
