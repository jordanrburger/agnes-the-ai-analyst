### Fixed
- **A reset link an admin sends keeps working when someone asks for a reset from
  the sign-in page.** A **Forgot Password?** request for the same address, or a
  sign-in that has to change a password, used to replace the admin's link, so
  anyone who knew the address could break it. The admin's link is now stored on
  its own (Postgres instances) and stays valid for 24 hours or until it is used;
  using either link cancels the other.
- **The admin Set password dialog says how the minimum is counted.** It now
  reads "At least 8 characters, not counting spaces at the start or end.", like
  the setup, reset and change forms.
