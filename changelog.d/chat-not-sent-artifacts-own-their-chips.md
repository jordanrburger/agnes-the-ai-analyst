### Fixed
- **A message refused for its artifacts keeps its own attachments.** The
  refused message used to put its artifact chips back into the composer on
  its own — evicting chips you had staged since when the two sets did not
  fit under the five-per-message cap — and its uploaded files stayed in the
  text as raw path lines. Now the *Not sent* message owns its text, its
  chips and its files; **Restore** is the only way they enter the composer,
  returns the files to the attachment strip as chips (their lines taken out
  of the text), and is all or nothing — when the chips or files would not
  fit beside what you have staged, nothing moves and the row says what to
  remove first.
- **A message that could not start sending keeps its chips where its files
  go.** When the connection failed before the message left, its artifact
  chips now come back to the picker exactly when its attached files come
  back to the strip — and never for a **Resend** of a *Not sent* message,
  whose chips (and files) stay on that message instead of riding along
  with your next, unrelated one. Nothing is dropped when they come back:
  had you staged other artifacts meanwhile, the strip goes over the cap
  and says "6 of 5 — remove one to send", and Send waits until you are
  back under it.
- **The artifact companion keeps the explanation for a refused
  attachment.** The refusal's own sentence ("remove it and send again") was
  replaced a moment later by the generic "could not answer:
  artifact_not_found" when the follow-up nack arrived; the sentence stays.
