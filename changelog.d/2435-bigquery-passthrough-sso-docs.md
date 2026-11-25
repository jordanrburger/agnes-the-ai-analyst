### Changed
- **The BigQuery passthrough setup guide now says what an instance that signs
  in through Entra or another single sign-on still needs from Google:** a
  Google OAuth client for the connect step, and a Google identity with the
  same email for every person who queries a passthrough table. It also shows
  how to keep Google off the login page while passthrough keeps working, and
  the user guide for connecting a Google account says a matching account is
  needed.
