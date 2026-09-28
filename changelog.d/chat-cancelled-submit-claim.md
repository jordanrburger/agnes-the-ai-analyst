### Fixed
- **A cancelled chat send no longer leaves "Resend" stuck for up to an hour.**
  A submit cancelled while its `client_msg_id` claim was being taken (a
  shutdown draining the connection, or the client aborting) could still have
  its claim acquired in the background after the cancellation was already
  handled, leaving it orphaned for the claim's full lifetime. Resend now
  reuses the same id successfully instead of being told the submit is busy.
