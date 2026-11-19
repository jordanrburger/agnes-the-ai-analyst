### Fixed
- **A question nobody answered now says so.** When Agnes asks a question and
  nobody answers before it times out, the chat shows "You didn't answer in
  time, so Agnes stopped here." with Ask me again, live and after a reload,
  instead of a muted "Timed out" line or nothing at all. A question with
  several steps keeps the answers already picked when you leave the chat and
  come back.
- **A failed answer reads the same after a reload.** When the AI model fails
  after Agnes has written part of an answer, the notice and its Details stay
  as they were instead of turning into a generic "couldn't finish" line, and
  the answer no longer shows twice when the turn ends.
- **Toasts in chat no longer cover the message box.** They sit just above it,
  on wide screens and on phones.
- **Copying an answer no longer leaves a tooltip behind.** The "Message
  copied" toast is the one confirmation; when the browser blocks the
  clipboard, it says how to copy the text instead.
- **Make it an agent waits for you.** The agent builder opens with the
  description in its message box, and nothing is created until you send it.
- **The key number appears as soon as it is looked up** instead of after the
  whole answer, and shows its currency when the data names one ("CZK 4.2M"),
  with the exact value on hover.
