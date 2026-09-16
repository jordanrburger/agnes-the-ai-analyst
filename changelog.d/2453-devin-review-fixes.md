### Fixed
- **A not-yet-onboarded user's post-login redirect now behaves the same
  regardless of sign-in method.** `resolve_post_login_redirect` sends a
  fresh user to `/how-it-works#connect` instead of the operator-configured
  home route, but the email-link, Keboola, and SSO callbacks never passed
  their `user_id` into it — only Google, Microsoft, and password logins did.
  A new analyst signing in through the other three providers landed on the
  wrong page instead of the setup flow. All six callbacks now pass their
  authenticated user id.
- **`agnes onboard --server-url` no longer hands `agnes init` a token saved
  for a different instance.** The saved-credential check accepted any
  locally-stored token without checking which server it belongs to, so
  re-onboarding a machine against a new deployment silently reused the old
  one's token and failed three steps later inside `agnes init`, never
  reaching the browser-sign-in fallback the flow promises. It now goes
  through the same server-matched check `_saved_credential_email_for`
  already used for the setup-code retry path.
