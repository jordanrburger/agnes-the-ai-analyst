### Fixed
- **A `.docx` or `.pptx` whose markup expands past 64 MiB is refused before it is parsed.**
  The check reads the archive's directory, so a small file that unpacks into
  hundreds of megabytes of XML no longer reaches the text-extraction step that
  runs for chat uploads. `.xlsx` keeps its own large-workbook route and is not
  subject to the limit.
- **An upload with no extractable text is now reported as unreadable, not as too large.**
  The agent is told no text could be read, that the file may be too large or
  complex, and to ask for a PDF or plain-text export. A refused `.docx`/`.pptx`
  carries the same PDF hint in its error message. An upload still being extracted is announced as arriving with a
  following message instead of being described as undeliverable.
- **The rendered `semantic/` files no longer appear in the Files drawer of a sandbox chat.**
  They are materialized for the agent to read, not produced by the conversation.
- **Downloading an agent's output file through the agent API keeps non-Latin file names.**
  The response uses the same attachment headers as the web chat, and HTML or SVG
  output is served as a plain download rather than as renderable content.
- **A chat whose first message is only an attachment is titled by the file name.**
  It was left untitled or titled `uploads/<file>`.
- **The agent is told to write deliverables directly in `outputs/`.**
  A file in a subfolder of `outputs/` is not collected.
