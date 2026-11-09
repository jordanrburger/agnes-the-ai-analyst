### Added
- **An Editor can read the page of an HTML artifact, not only its Markdown
  companion.** `agnes artifact read --html` and MCP
  `artifact_read(representation="html")` return the stored page, so it can be
  changed and republished; `read --source` now says when the page is available.
  The user guide has the full recipe under *Changing an HTML artifact from the
  command line*. Editors only, while `artifact_space_reader` is on.
