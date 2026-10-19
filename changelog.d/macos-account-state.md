### Fixed
- **The macOS app no longer says "Signed out" while your CLI is signed in.**
  When the server is down, slow or unreachable, the account menu now says
  "Can't reach" your server with Try again, a banner explains you are still
  signed in, and what was already loaded stays on screen while the app retries
  on its own: after 5, 15 and 30 seconds, then with every regular refresh
  while the window is open. As long as the CLI still points at the same
  account, the sidebar keeps your Agents and Channels sections and the Inbox
  row during the outage instead of collapsing. Only the CLI's own "not signed
  in" or "expired" answer signs the app out.
- **A signed-out macOS app offers Sign in in its account menu, never Sign
  out**, and Sign in opens your browser. Signing in from a terminal is picked
  up on its own: the app checks your sign-in when you switch back to it, on
  Try again and every minute, also while signed out.
- **A rejected credential shows "Access rejected" with the server's reason in
  the macOS app** instead of a generic signed-out screen, and a broken or
  missing CLI shows "Agnes CLI unavailable" rather than a sign-out. When the
  CLI runs but cannot answer (a damaged stored sign-in, say), that state also
  offers Sign in. A rejected or signed-out account no longer leaves the
  previous account's conversations and channels on screen.
- **An authentication error from one screen of the macOS app re-checks your
  sign-in instead of signing you out**, so a late error from an earlier login
  cannot undo a newer one.
