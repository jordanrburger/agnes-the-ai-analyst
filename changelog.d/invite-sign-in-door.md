### Fixed
- **An invitation no longer asks for a password when the person signs in through
  an identity provider.** If SSO applies to the invited address, or Google or
  Microsoft accepts its domain through `auth.allowed_domain`, the email now links
  to sign-in and no setup token is created. The same happens when password
  sign-in is turned off, where the link used to end on a 404. Everyone else still
  gets the set-a-password invitation.
- **People whose domain signs in through Google or Microsoft can no longer give
  themselves a password.** While a domain is on `auth.allowed_domain` and one of
  those providers is on, a person with no password is sent to sign-in from
  **First Time? Sign Up**, gets no reset link from **Forgot password**, and an
  earlier setup or reset link stops working, and neither can a magic link be used
  to set a password. Existing passwords keep working. Where password sign-in is on,
  an admin can still send a reset link, except to an address SSO applies to or an
  account managed through Google groups; a link sent before this release has to
  be sent again.
