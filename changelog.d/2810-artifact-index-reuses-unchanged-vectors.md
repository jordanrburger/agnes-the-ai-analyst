### Changed
- **Editing an artifact embeds only the text that changed.** Every edit used to send all sections of
  the artifact to the embedding model again (17 on average). A section, or a window of a long section,
  whose text is unchanged now keeps its stored vector when the model is the same; a changed model still
  embeds everything. The stored index is the same as after a full re-index.
