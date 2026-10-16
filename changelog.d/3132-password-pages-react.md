### Changed

- The set-up-account, reset-password and change-password pages now run in the new web app. They keep the same steps, messages, redirects and password rules; the previous pages stay reachable under `/_legacy/auth/password/...` while the migration runs.
- Change password opens only in a signed-in browser session: a personal access token or another non-interactive credential gets `403 interactive_session_required` on the page as well as on the form submission.
