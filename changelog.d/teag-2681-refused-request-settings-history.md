### Fixed
- **Settings history no longer lists a refused request as a change.** A request
  to change a key or secret that the server refused (for example a non-admin
  calling an admin AI-key endpoint and getting 403) used to appear in
  Settings → History as "AI key: updated" under that person's name, although
  nothing changed. History, the "restart needed" list and the "settings
  changed since this connection test" marker now skip refused requests; the
  attempt itself stays in the audit trail with its status.
