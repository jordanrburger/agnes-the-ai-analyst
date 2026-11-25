### Changed
- **Editing an artifact embeds only the sections that changed.** Every edit used to send all sections of
  the artifact to the embedding model again (17 on average). A section whose text is unchanged now keeps
  its stored vector when the model is the same; a changed model still embeds everything. On a CPU-only
  instance this turns about a minute of indexing per edit into a few seconds. The stored index is the
  same as after a full re-index.
