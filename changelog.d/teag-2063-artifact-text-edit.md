### Added
- **Change text on an HTML artifact without touching its design.** An Editor, or an agent the owner let
  edit the artifact's content, names text exactly as the home page shows it and the new text that replaces
  it; Agnes publishes a new version in which only that text changed and every other character, markup,
  styles and scripts included, stays as it was. Text in scripts, styles, attributes, the page title and SVG
  is never changed, text that appears more than once is refused with the places it appears, and a Markdown
  companion is changed the same way or nothing is published. Retrying with the same idempotency key returns
  the first result. `agnes artifact text-edit`, MCP `artifact_text_edit`, `POST /api/artifacts/{id}/text-edits`.
  Off by default behind the `artifact_content_and_design_separation` switch. See
  [Change text without touching the design](/documentation/artifact-text-edit).
