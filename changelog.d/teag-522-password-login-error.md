### Fixed

- **A wrong password on the password sign-in page now says so.** The page shows
  "Incorrect email or password" (or the deactivated-account or server-error
  message) above the form instead of reloading it blank, and the page you were
  going to (`?next=`) is kept, so a successful retry lands there instead of on
  the home page. The email-link sign-in keeps `?next=` too when it sends you
  back to the sign-in page because mail delivery is unavailable or failed.
