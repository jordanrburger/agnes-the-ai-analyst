### Fixed
- **A single line break in an issue report or comment shows as a new line
  again** on `/me/issues` and `/admin/issues`, so a reporter's Enter and a
  support reply's line breaks no longer run together into one line. A blank
  line still starts a new paragraph, and lists, quotes and code blocks keep
  their shape. A `mermaid` or `flint` code block and an inline `icon:<name>`
  in an issue body now stay code instead of being drawn as a diagram or an
  icon.
