### Fixed
- **Server config no longer says a save needs a restart when it doesn't, or
  when a restart from Agnes wouldn't help.** Saving the email sender address
  now reports it as applied right away, because the next email already uses
  it. A save that only the server operator can apply (Telegram) now says so
  instead of "applies after Agnes restarts".
- **Integrations says plainly whether a mail relay is set up.** The area
  summary shows "Email relay set up" once `SMTP_HOST` is set. When it isn't,
  the warning names what the operator must set: `SMTP_HOST`, plus `SMTP_USER`
  and `SMTP_PASSWORD` if the mail server asks for a login. When the server
  sets the sender with `SMTP_FROM` or `EMAIL_FROM_ADDRESS`, the sender field
  is shown as set by the server instead of offering a save that changes
  nothing.
