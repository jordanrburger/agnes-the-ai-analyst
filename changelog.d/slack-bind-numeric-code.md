### Fixed
- **The Slack "connect your account" link works again.** Opening
  `/slack/bind?code=<code>` showed "Nothing to bind" because the page's
  router read the all-digit code as a number and then discarded it. The page
  now accepts the code either way and links the Slack identity.
