### Changed
- **A workflow action waiting for your approval reads as a short card.** An artifact update opens with one
  sentence that names the artifact by its title (when you can open it) and its version note, instead of the
  artifact's id twice and the action's technical name. The Markdown it publishes shows rendered first, clamped
  with "Read more", and **Exact text** beside **Preview** shows exactly the text that is sent; the warning about
  invisible characters stays above either view. "Where the values come from" starts folded, and when the approval
  was asked and when it expires are one line under Approve and Reject. The same card is on the run page, the
  workflow's Approvals tab and the approval's own page, and on the run page a step that waits for your approval
  no longer lists the planned action's technical facts. Approve still asks you to confirm. The approvals API adds
  `destination_titles` and `markdown_fields` to each item. See `/documentation/workflows`.
