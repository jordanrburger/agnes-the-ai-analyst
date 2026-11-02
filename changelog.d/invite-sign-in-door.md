### Fixed
- **An invitation no longer asks for a password when the person signs in through
  an identity provider.** If SSO applies to the invited address, or Google or
  Microsoft accepts its domain through `auth.allowed_domain`, the email now links
  to sign-in and no setup token is created. The same happens when password
  sign-in is turned off, where the link used to end on a 404. Everyone else still
  gets the set-a-password invitation.
