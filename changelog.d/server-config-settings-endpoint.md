### Added

- **Typed endpoints for the redesigned Server config page.**
  `GET /api/admin/server-config/settings` (admin only) returns every setting
  as one list: label, area and group, whether it is one of the few
  essentials that lead its area (with the control to show), plain labels for
  choices, Basic or Advanced, kind, the value in force, where it came from
  (default, changed here, config file or an environment variable), whether it
  is locked, what a save does (live, restart or deploy) and whether it needs
  a confirmation. Secret values are never returned, only whether one is
  stored.
  `GET /api/admin/server-config/overview` returns what needs attention
  (sign-in open to any Google account, no AI key, email can't be sent, chat
  on without a key), a one-line status for each area, setup progress, whether
  this server can restart itself, and the settings saved since the last start
  that still need a restart to apply (with the processes each one needs). A
  check that fails is reported as "couldn't check" instead of breaking the
  response.
  `GET /api/admin/server-config/history` lists recent configuration changes in
  plain language ("Web chat: off → on", "Slack secret: updated"), optionally
  for one area. A new switch, `features.server_config_redesign`
  (`AGNES_SERVER_CONFIG_REDESIGN`), shows the redesigned page at
  `/admin/server-config-next` next to the current one.

### Internal

- `POST /api/admin/server-config` now declares a typed response
  (`ServerConfigUpdateResponse`); the response itself is unchanged.
