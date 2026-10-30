### Changed
- The "check your email" screen after asking for a sign-in link is now part
  of the React sign-in page: it names the address, the link's lifetime and,
  in local development, the link itself, and "Try a different email" goes
  back to the form without a reload.
- The SSO test sign-in result opens at `/admin/sso/test-result`, a React page
  that reads the result through `GET /api/admin/sso/test-result`.

### Removed
- The server-rendered result pages of the email, password and SSO sign-in
  forms (`login_magic_link_sent.html`, `_message.html`, `password_reset*.html`,
  `password_setup.html`, `sso_test_result.html`). A plain form post to
  `/auth/email/send-link/web` now redirects to `/login/email?sent=1`; the
  password reset and setup endpoints answer JSON, which their React pages
  already use.
