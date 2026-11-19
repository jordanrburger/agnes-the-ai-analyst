### Changed
- **An account for someone outside the instance's sign-in domains now needs an admin's confirmation in the web.**
  When `auth.allowed_domain` is set and the address is outside it, **People** and the group member picker ask
  before the account is created and say how that person will be able to sign in. `agnes admin add-user`, a
  personal access token and an agent acting for an admin can no longer create such an account: they are refused
  and pointed at the People page (`POST /api/users` answers `409 outside_domain_needs_confirmation` until
  `confirm_outside_domain` is sent from a signed-in browser session, and `403 interactive_session_required` to
  a token). Activating a deactivated account outside those domains is refused to a token the same way
  (`agnes admin activate`), and stays available on People. An instance with no sign-in domains set is
  unaffected.
