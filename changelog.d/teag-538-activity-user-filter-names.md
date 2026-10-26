### Fixed
- **The Audit log's Filter → User menu shows people by name.** `/admin/activity`
  listed users by email address; the menu and its chips now show the display
  name, fall back to the email for a user without one and to the user id for a
  user that no longer exists, and add the start of the id when two users share
  a name. Selecting a user still puts its id in the URL.
