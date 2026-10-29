### Added
- **Suggest a note for everyone from the Memory page and the chat** (behind the `memory_promotion` switch, off
  by default). On Settings → Memory, an active note offers **Suggest for everyone**, which opens a dialog with a
  drafted statement to edit and send for review while the note stays yours; the note then shows that it is
  under review (with **Withdraw suggestion**), was shared with the organization, or led to a correction. A note
  waiting for you can be suggested through the same dialog, from the page or from the line in the chat, and
  shows the organization knowledge you already receive that it most resembles. Reviewers see a promotion's
  evidence as "Suggested for everyone", with no conversation behind it. `GET /api/v1/agents/{id}/memories`
  gains `organization_statement` on a waiting note of your own default agent, and
  `POST …/promotion-draft` also drafts for a waiting note.
