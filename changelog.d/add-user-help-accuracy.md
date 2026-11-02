### Fixed
- **`agnes admin add-user --help` now describes what a new account gets.** It
  said a new user has no group memberships and no way in without `--invite`;
  every new account joins the Everyone group, and someone whose email domain is
  allowed can sign in through Google, Microsoft or SSO without an invitation.
