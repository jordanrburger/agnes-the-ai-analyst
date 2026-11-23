### Fixed
- **Agent conversations on a Computer no longer turn read-only when plugins change.**
  When a paused conversation whose runner is on a Computer comes back after a
  plugin update, a marketplace sync or a deploy, Agnes removes the plugins it
  installed in the Computer's home (plugins you installed yourself stay), then restarts the conversation on the same
  Computer with your current plugins. The conversation keeps its history and the
  Computer's files. If the cleanup cannot be confirmed, the conversation moves to a
  fresh sandbox instead, as other conversations already do.
