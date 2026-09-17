### Fixed
- **Opening a conversation no longer flickers.** Every click on a chat in the
  history list (and every "+ New chat") painted the transcript twice a few
  hundred milliseconds apart: once from the REST load, then again when the
  socket's `ready` frame re-ran the same full wipe-and-rebuild to reconcile a
  turn that might have finished in between. The reconciliation now fetches
  and compares before it redraws (`reconcileHistory` in `chat.js`), so the
  second paint happens only when the transcript actually changed.
- **The history list no longer shows conversations with nothing in them.**
  "+ New chat" creates a session row immediately, and the rail drew it as
  "Untitled chat": it vanished when the next "+ New chat" archived it,
  survived a reload as a ghost that opened into nothing, and disappeared
  minutes later when the server's empty-session sweep caught up. Both
  renderers (the /chat sidebar and the rail on every other page) and the
  Cmd+K conversation palette now wait for the first message; the row
  appears, titled, once there is one.
- **"+ New chat" no longer drops the composer to the bottom for a moment.**
  The gesture hid the landing before the session existed and only showed it
  again after the create, sidebar and history round trips, so the input
  jumped to the foot of an empty panel and back. The landing now stays put
  (or, from a thread, is drawn the moment the create returns).
- **A prompt typed right after "+ New chat" can no longer land in the
  previous conversation.** The created session became the active one only
  after the sidebar refresh; for that round trip the composer was live while
  the old conversation's socket was still the target. The new session is
  made current the moment it exists.
