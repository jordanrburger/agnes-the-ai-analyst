### Fixed
- **With super admin mode on, a Content admin refused the artifact instance view,
  or a settings change such as readership on someone else's artifact, is told a
  super admin is needed and whom to ask.** `GET /api/artifacts?view=instance`
  and `/api/artifacts/facets` answered `403 admin_required` ("the instance-wide
  view is for admins"), and routes that need the Editor or Owner level answered
  `403 insufficient_level`. Both now answer `403 super_admin_required` with a
  message that names super admins and a hint pointing to the new list below;
  `agnes artifact list` prints both, and the Artifacts page shows the message
  with the super admins' names. A non-admin keeps `admin_required` and
  `insufficient_level`. Who may do what is unchanged.

### Added
- **Anyone signed in can see who the super admins are.**
  `GET /api/me/super-admins` and `agnes super-admins` return each super admin's
  name and email, and nothing else, or `mode: off` while super admin mode is
  off. They are for a person with their own session or personal access token;
  agents, service accounts and chat or MCP credentials are refused. The CLI's
  error rendering adds the same pointer to any `super_admin_required` refusal.
