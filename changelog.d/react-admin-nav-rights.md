### Fixed
- **Session analysis, Analyst sessions, Audit log and Open questions are back in the
  admin navigation** on instances with `spa_client_navigation` on. The React navigation
  hid every row that depends on Transcript access or Audit log access, even for admins
  who hold them; the pages themselves stayed reachable by URL. It now follows the same
  rights as the server-drawn navigation.
