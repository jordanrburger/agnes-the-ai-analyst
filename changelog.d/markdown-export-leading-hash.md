### Fixed
- **Text that starts with `#` stays text in Markdown exports.** Converting HTML to Markdown (artifact
  Markdown export, `artifact_read` of an HTML version without a companion, the reading text of composed artifacts)
  turned a paragraph or list item such as `# of users` into a heading; a leading `#` in text (not in code) is now
  escaped as `\#`.
