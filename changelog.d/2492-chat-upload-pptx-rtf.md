### Fixed
- **Chat file uploads now accept `.pptx` decks and `.rtf` documents.** Both
  were rejected before even though the rest of the product already treats
  them as first-class documents — decks render slide by slide, and the
  ingest pipeline already converts both. A rejected upload now also names
  the actual content type that was refused and lists what IS accepted,
  instead of reading the same as an oversized file or a bad filename.

### Internal
- The chat-upload content-type allowlist moved to `src/chat_upload_types.py`
  so the upload endpoint's validation and the agent-facing prompt (what an
  agent tells a user it can receive) read the same list — the two had
  silently drifted apart, which is how a user was told a `.pptx` was fine to
  attach while the endpoint still refused it.
