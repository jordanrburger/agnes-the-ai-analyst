### Fixed
- **Agnes is in your agents list from your first sign-in.** The built-in
  default agent used to appear only after you started your first chat, so a
  new user opening Agents saw an empty list. It is now created with the
  account: at first sign-in, when an admin adds the user, and for an
  instance's first admin. An existing account that never chatted gets it at
  its next sign-in through Google, Microsoft, SSO, Keboola or an email link,
  or at its first chat as before. Two sign-ins at the same moment no longer
  risk creating Agnes twice.
