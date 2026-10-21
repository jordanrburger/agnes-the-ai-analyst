### Fixed
- **Session Download links on the admin user page work again.** Each link on
  `/admin/users/{id}` (React and classic page) now addresses the exact session
  file the row shows, so the download no longer answers 400 "session_file must
  be a plain basename" for sessions stored under a folder (TEAG-539).
