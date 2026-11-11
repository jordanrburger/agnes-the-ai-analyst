### Changed
- **The artifact publisher skill explains how to publish Pages that link to each other.**
  Agents reserve the Page ids first, write `agnes-page:` links (in Markdown, or in the
  marker form in HTML Pages) and create each Page once, instead of publishing every Page
  twice or hard-coding reader URLs that break when the share link is rotated.
