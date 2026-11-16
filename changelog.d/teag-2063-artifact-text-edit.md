### Added
- **Change chosen text in any version of an HTML artifact; markup, styles and scripts stay as they are.** An
  Editor, or an agent the owner let edit the artifact's content, names text exactly as a reader sees it, or by
  a span id from the version's outline, and the new text that replaces it; Agnes publishes the result as the
  new version, built from the version you chose, even an older one, so an earlier look can come back with
  today's numbers. Every edit answers with a receipt from Agnes: the version published and the one it started
  from, fingerprints of the page before and after, whether the markup stayed the same and how many texts
  changed. How the page looks is not checked. Text in scripts, styles, attributes, the page title and SVG is
  never changed, text that appears more than once is refused with the places it appears, and a Markdown
  companion is changed the same way or nothing is published. `agnes artifact edit` and `agnes artifact
  outline`, MCP `artifact_edit` and `artifact_outline`, `POST /api/artifacts/{id}/edits` and
  `GET /api/artifacts/{id}/versions/{n}/outline`. Off by default behind the
  `artifact_content_and_design_separation` switch. See [Artifacts](/documentation/artifacts).
