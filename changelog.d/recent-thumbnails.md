### Changed
- **Recent is easier to scan.** Each row in Artifacts → Recent now starts with
  a 4:3 preview, the card shape: page screenshots fill it, a wide cover image
  shows whole on a soft blur of itself instead of being cut off, and an
  artifact without either shows the card's sketch. Under the title you see
  the owner with their avatar ("You" for your own), **Final** when it is final,
  and **Updated since you opened** when someone else published a change after
  your last visit (your own edits never count). Artifacts you can no longer
  open take a single quiet line instead of a full row. On phones the preview is
  smaller and "Opened …" moves under the title. The Recently opened API now
  also returns `cover_url`, `cover_source`, `content_kind`, `presentation`,
  `data_mode`, `verifiable_numbers`, `owner_user_id` and `changed_since_opened`
  for items you can open.
