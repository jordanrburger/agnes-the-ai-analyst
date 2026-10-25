### Added
- **Agnes now answers whatever you type in the browser editor.** The Agnes box always sends, with
  or without selected text. Agnes reads your message with the selected text and the text of the whole
  document (without code, diagrams, link targets and image contents) and decides: answer a question,
  rewrite the selection, add new text (a checklist works too) after the paragraph you were in or at the
  end, or draw a diagram (a selected heading is drawn from, not rewritten). You see the result, and where
  an addition will go, before you accept it as one step that Undo removes. A request you send keeps
  running when you click elsewhere or select other text, and its result waits in the conversation; if the
  text it was meant to replace was edited meanwhile, one click on **Ask again** re-sends it. The message and
  document text go to the configured AI model and count against the same daily limit; a diagram counts as
  two requests. Your text stays in the box if the request is refused. A rewrite that cannot replace the
  selection in place now offers **Insert below the selection** next to **Copy text**.

### Changed
- **One switch for the browser editor and everything Agnes does in it.** `artifact_web_editor` now also covers
  the assistant, diagrams and the message box; `artifact_editor_assistant` and `artifact_editor_diagrams` are
  gone (they never shipped as defaults). A leftover key in `instance.yaml` or the admin overlay is ignored and
  does not break loading the configuration or `agnes admin config apply`.
