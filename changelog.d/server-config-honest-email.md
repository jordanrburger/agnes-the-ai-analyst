### Fixed
- **Server config no longer says a save needs a restart when it doesn't, or
  when a restart from Agnes wouldn't help.** Saving the email sender address
  now reports it as applied right away, because the next email already uses
  it. A save that only the server operator can apply (Telegram) now says so
  instead of "applies after Agnes restarts".
- **Integrations says plainly whether Agnes can send email.** The area summary
  shows "Email works" once a mail relay is set. When it isn't, the warning
  names what the operator must set: `SMTP_HOST`, `SMTP_USER` and
  `SMTP_PASSWORD`.
