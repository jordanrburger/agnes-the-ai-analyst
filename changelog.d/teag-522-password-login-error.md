### Fixed

- **A wrong password on the password sign-in page now says so.** The page shows
  "Incorrect email or password" (or the deactivated-account or server-error
  message) above the form instead of reloading it blank, and the page you were
  going to (`?next=`) is kept, so a successful retry lands there instead of on
  the home page. A failed magic-link email send keeps `?next=` on its way back to
  the sign-in page too.
