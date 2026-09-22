### Fixed
- **A chat message that never reached the server no longer vanishes with no
  trace.** A dropped or reconnecting WebSocket, a reconnect that ran out of
  retries, or a server-side error between receiving a message and saving it
  used to silently erase the submit — no error, no draft kept, and no
  persisted row. The message now stays in the transcript marked "Not sent",
  with a Resend and a Discard, and a server-side send failure answers on the
  same connection instead of closing it outright — for the conversation's
  owner and for a co-driver alike. A resend keeps the original message
  identity, so a message that turns out to have arrived after all is never
  duplicated, and the composer — with whatever was typed since — is left
  alone. The server acknowledges every saved message, so only a message that
  was really never saved is offered for a resend; one that was saved but did
  not reach the agent is left in the transcript with a note instead. After a
  reconnect the conversation checks with the server which messages arrived —
  by message identity on the Postgres app-state backend, so another tab of
  the same person sending the same words can no longer hide a loss (the
  frozen DuckDB backend keeps no message identity and still matches by
  text). A sign-in that expires
  mid-send keeps the already-uploaded attachments with the draft, and one
  that expires while a reconnecting conversation is still checking on a sent
  message keeps that message too. A message the chat engine did not take in
  time is marked the same way, and these answers reach the tab even while
  the server's coordination backend is down. Messages still waiting to be
  sent survive a page refresh of that conversation, and a resend while the
  server is still saving the original is waited out rather than mistaken for
  a duplicate.
