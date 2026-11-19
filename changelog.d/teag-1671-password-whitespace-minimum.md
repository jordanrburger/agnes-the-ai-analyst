### Fixed
- **An account password must have 8 characters besides spaces at its start or end.** Admin
  set-password, the reset and setup links, self-service password change and first-admin
  bootstrap accepted a password of eight spaces, or seven characters and a space, and the
  account then signed in with it. Every path now applies the same rule as artifact link
  passwords; the password is still stored exactly as typed, so existing passwords keep working.
  First-admin bootstrap now refuses a password shorter than 8 characters, which the setup page
  already enforced in the browser, and `agnes setup bootstrap` reports that refusal instead of
  a connection error.
