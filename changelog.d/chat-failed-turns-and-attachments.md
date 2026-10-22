### Changed
- **Chat's "+" menu matches Home's.** Same five items in the same order, with icons and short hints (Data file, Image or document, Artifact, Skill, agent or plugin, Previous upload). Data file and Image or document open the file picker straight away and the file appears as a card in the composer while it uploads, the same way a paste or drop does. The separate upload dialogs, and their "Save as queryable table" option, are gone.
- **A failed answer reads calmly.** The error in the conversation is a grey note with a small red mark, one sentence, a Retry button and a folded Technical details disclosure, instead of a red box. The "connections not connected" note above the conversation is a proper inline note aligned with the transcript, with a labelled close button.

### Fixed
- **A chat that failed keeps its error when you come back.** The failed turn is saved with the conversation, so reopening it shows the same error and Retry instead of only your question.
- **An upload that can't be added says why on its card.** The reason shows under the file name instead of in a toast that disappears.
- **The Files count no longer drops to zero on reload** on an instance without a chat engine; uploads in the conversation are still listed.
