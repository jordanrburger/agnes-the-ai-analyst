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
- **The browse dialog offers every format the endpoint accepts.** The `accept`
  list and the visible hint under the drop zone were written out by hand, so
  they still said "PDF · PNG · … · TXT · MD" after the server started taking
  `.pptx` and `.rtf` — a user could drop such a file and it worked, but could
  not pick it, which read as the file being the problem. Both are now derived
  from the same allowlist the endpoint validates against, and the agent prompt
  names images and data formats alongside documents instead of only the latter.
  A `.jpeg` (or `.markdown`) is no longer described as unsupported either: the
  label map keeps one canonical spelling per type, so the alias was missing
  from the prompt — which is told to refuse what it does not see — and from the
  endpoint's own refusal message. Both now carry it; the visible hint stays on
  canonical labels, where a shorter line is the point.
