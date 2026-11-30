### Fixed
- **A plugin, data package or Store item shared with Everyone no longer
  reaches a service account.** A service account's PAT was handed plugins
  granted to Everyone as Required, could be served Everyone plugins, and saw
  Everyone data packages in its Library stack and `agnes pull` manifest, although
  the Everyone scope reaches people only. Grants to the service account's own
  groups still apply.
