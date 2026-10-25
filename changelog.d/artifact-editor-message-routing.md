### Added
- **Agnes now answers whatever you type in the browser editor.** With message routing turned on
  (`artifact_editor_message_routing`, needs the editor and its assistant), the Agnes box always
  sends. Agnes reads your message with the selected text and the text of the whole document
  (without code, diagrams, link targets and image contents) and decides: answer a question,
  rewrite the selection, add new text after the paragraph you were in or at the end, or draw a
  diagram (when diagrams are on; a selected heading is drawn from, not rewritten). You see the
  result, and where an addition will go, before you accept it as one step that Undo removes.
  The message and document text go to the configured AI model and count against the same daily
  limit; a diagram counts as two requests. Your text stays in the box if the request is refused.
  With the switch off, typing without a selection still cannot be sent, and the box now says why.
  A rewrite that cannot replace the selection in place now offers **Insert below the selection**
  next to **Copy text**.
