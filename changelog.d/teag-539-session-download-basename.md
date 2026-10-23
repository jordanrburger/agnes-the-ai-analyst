### Fixed
- **Session Download links on the admin user page work again.** On
  `/admin/users/{id}` (React and classic page) a session stored under a folder
  now downloads from that folder through the admin session download route,
  instead of answering 400 "session_file must be a plain basename" (TEAG-539).
