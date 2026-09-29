### Fixed
- **A message that was not sent keeps its own attached artifacts.** A
  refused or undelivered message with artifact chips used to put them back
  into the composer on its own — evicting chips you had staged since when
  the two sets did not fit under the five-per-message cap, and, after a
  Resend that failed before the socket, attaching them to your next,
  unrelated message as well. Now a *Not sent* message owns its text and
  chips; **Restore** on it is the only way they enter the composer, and it
  is all or nothing — when they would not fit beside what you have staged,
  nothing moves and the row says "Remove some attached artifacts first."
- **The artifact companion keeps the explanation for a refused
  attachment.** The refusal's own sentence ("remove it and send again") was
  replaced a moment later by the generic "could not answer:
  artifact_not_found" when the follow-up nack arrived; the sentence stays.
