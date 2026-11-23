### Changed
- **Editors get the Agnes panel on every artifact they manage while `artifact_agnes_panel` is on**, even when Ask Agnes is off for readers on that artifact or the instance. The viewer context answers `agnes_panel` (managers to ask and edit, readers to ask when Ask Agnes is on). Before, an artifact without Ask Agnes sent "Edit with Agnes" to a new chat on Home.
- With the switch on, an earlier change can be undone on its own when no newer change edits the same text (`POST /api/artifacts/{id}/working-copy/restore` takes `only`); otherwise Undo is disabled with the reason. A message sent while Agnes is still editing is queued. Fast follow-up typed edits always land in order. Version notes list the changes in plain words, for example `Edited with Agnes: changed "9%" to "11%"; added "Go team."`.
- In the Markdown editor, Agnes changes stay marked while you type, the change count matches the reading view, a change that cannot be written as Markdown keeps the earlier text, warns before leaving and keeps Discard and Publish.
- The Artifacts list's unpublished-changes banner includes HTML artifacts (`GET /api/artifacts/working-copies` rows carry `kind`), linking to the artifact.
- Readers asking Agnes to change a page are told only editors can, and pointed to comments.
- These apply with the switch off too: the "published" banner names who published, a reader's comment composer says who can see the comment, a side panel with one tab hides its tab strip, comment passages snap to whole words, the selection chip opens below the selection, the Artifacts list says "N with unpublished changes" instead of "N in the editor", Markdown editor publishes get a plain version note, and a direct HTML text edit without a note gets one naming the change (`Edited: changed "9%" to "11%"`) instead of "Text edit: 1 replacement".

### Fixed
- The automatic version note can no longer fail a publish, and the reader comment list no longer fails when the head version cannot be rendered.
