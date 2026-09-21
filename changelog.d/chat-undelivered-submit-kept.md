### Fixed
- **A chat message that never reached the server no longer vanishes with no
  trace.** A dropped or reconnecting WebSocket, a reconnect that ran out of
  retries, or a server-side error between receiving a message and saving it
  used to silently erase the submit — no error, no draft kept, and no
  persisted row. The text now comes back to the composer with a note saying
  it needs to be sent again, and a server-side send failure answers on the
  same connection instead of closing it outright — for the conversation's
  owner and for a co-driver alike. The server acknowledges every saved
  message, so only a message that was really never saved comes back for a
  resend; one that was saved but did not reach the agent is left in the
  transcript with a note instead of being duplicated. A sign-in that expires
  mid-send keeps the already-uploaded attachments with the draft, and one
  that expires while a reconnecting conversation is still checking on a sent
  message keeps that message too. A message the chat engine did not take in
  time comes back the same way, and these answers reach the tab even while
  the server's coordination backend is down.
