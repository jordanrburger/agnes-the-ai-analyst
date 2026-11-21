### Changed
- **The way into Agnes looks like Home.** Sign in, the password and email-link
  pages, the Log out confirmation, password reset, account setup and the
  email-link confirmation now share one glass panel over the same living light
  as the Home page. `/login` greets you for the time of day and shows the main
  sign-in methods first and the others under **or**, labelled "Continue with
  Google", "Use email and password", "Email me a sign-in link". The password
  page is one form with **Forgot password?** beside the password and **Request
  access** at the end instead of tabs, and password fields can show what you
  typed. The panel of feature cards and the "Made by" line are gone.
  Signed-out pages always use the new look, whatever the `new_look` switch
  says, so the first screen matches Home on every instance. Log out also offers
  **Stay signed in**.

### Removed
- **`instance.hide_login_features` and `AGNES_INSTANCE_HIDE_LOGIN_FEATURES`.**
  The sign-in page no longer has feature cards to hide, so the setting is gone
  and `GET /api/auth/login-options` no longer returns `hidden_features`. An
  `instance.yaml` that still sets it is ignored.
