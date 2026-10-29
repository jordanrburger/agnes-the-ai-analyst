### Fixed
- **Admin app-list visibility is described consistently.** Correction to the
  2026.44.0 release note: an admin's default app list and `view=all` show every
  app on the instance, just like `view=instance`; `view=mine` narrows to owned
  or collaborated apps and `view=shared` to apps reachable through grants.
  Apps visible only through admin rights carry `visible_as_admin=true`.
  This clarifies existing behavior, not a change to access rules. The
  `data_apps_list` MCP tool's stdio description now matches this behavior.
- **`agnes app list` marks apps visible only through admin rights.** Its
  **VISIBILITY** column shows "Visible as admin" for those apps, matching the
  web list. Apps you own, collaborate on or were granted access to have no
  mark; `--json` output is unchanged.
