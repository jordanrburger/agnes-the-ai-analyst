### Added
- **Readers can send answers from a form inside an artifact.** An Editor turns
  on "Readers may send answers from the document" (`form_responses`, also
  `agnes artifact settings --form-responses` and the `artifact_settings` MCP
  tool); the document's form then calls `Agnes.respond({title, body})`, the
  reader confirms the exact text in an Agnes window, and it is saved as a
  comment marked `origin=form`. Read the answers with
  `agnes artifact comments --origin form` or `artifact_comments(origin="form")`.
  The `artifact-publisher` skill gains a "Feedback form" recipe.
