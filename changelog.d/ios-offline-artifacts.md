### Added
- **iPhone app: save an artifact to read it without a connection.** **Save for
  offline** saves the artifact with all its Pages; **On this phone** lists the saved
  copies, and a saved copy opens by itself when the server cannot be reached or does not
  answer within 4 seconds. A saved copy cannot send anything out, is checked with the
  server, locks when it could not be checked for 7 days and is removed on sign-out.
  Password-protected artifacts, live data, sheets and Spaces that open on their list
  cannot be saved. Off until an admin turns on the `artifact_offline_copies` switch; turning
  it off again deletes the saved copies on a phone the next time it connects, so a phone
  without a connection can open them for up to 7 days after its last check.
