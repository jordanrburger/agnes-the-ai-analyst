### Fixed
- **Pages no longer list admin-only paths to people who are not admins.**
  The route table sent with every page leaves out the admin pages for signed-out
  visitors and non-admin members, so the instance's admin surface is not
  readable from the page source. The page being opened is always included, so a
  refused admin page still shows its message inside the app.
