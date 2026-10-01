### Fixed
- **A comment sent while Agnes restarts is no longer lost behind a raw error.**
  On an artifact's review page, posting a comment, a reply or a status change
  while the instance is being updated showed the proxy's HTML maintenance page
  as an error. The page now says Agnes is restarting, keeps the text and sends
  it automatically every 10 seconds for up to three minutes. Before each
  resend it checks whether the comment already landed, so a write that was
  saved behind the error is not posted twice; cancelling the passage composer
  stops the resend. A gateway timeout is reported instead of resent.
