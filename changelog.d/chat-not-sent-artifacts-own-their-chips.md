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
- **A message the chat could not even start sending is kept as *Not
  sent*, exactly as sent.** When the connection or the conversation ticket
  failed before the server took the message, the chat used to put the text
  back into the composer, its uploads back into the strip and its artifact
  chips beside whatever you had staged since — merging it with the message
  you were already typing, filing it under the conversation you had since
  switched to, and offering a "Try again" that sent a second copy. Now the
  message becomes a *Not sent* row in the conversation it belongs to — shown
  there when you are still in it, waiting there when you come back — that
  owns its text, its uploads and its chips; its **Resend** sends that same
  message again (the same message, never a duplicate), **Discard** drops it,
  and the message box is left exactly as you have it. A message with no
  words — a screenshot sent on its own — is kept the same way, its file
  named on the row; the first message of a new chat is kept in the chat
  that send created, never in one you opened meanwhile; and when the
  message is kept in a conversation other than the one on screen, a short
  notice names it instead of a line in the wrong transcript. Every *Not
  sent* row now keeps its uploads, also one whose send failed after the
  connection was up, and across a page refresh; a first message whose chat
  could not be created survives a refresh too, on the landing, until Resend
  creates the chat. **Restore** returns uploaded files to the attachment
  strip as chips (their lines taken out of the text), all or nothing like
  the artifact chips. A conversation that holds a *Not sent* message is
  never archived as empty by **New chat** or an agent switch, and reopens
  as a thread; a file still uploading when the send failed is kept on the
  message and saved again once it finishes (reload before that, and Resend
  reports it as not uploaded); a Resend that fails while you are in
  another conversation keeps the message in its own; a resent first
  message shows its artifact chips again.
- **The artifact companion keeps the explanation for a refused
  attachment.** The refusal's own sentence ("remove it and send again") was
  replaced a moment later by the generic "could not answer:
  artifact_not_found" when the follow-up nack arrived; the sentence stays.
