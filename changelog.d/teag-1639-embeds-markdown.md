### Added
- **Embeds in Markdown pages and the web editor.** Write `[Title](URL){embed}`
  right after a link to a YouTube, Vimeo, Loom or Figma file, or a Google
  Sheets or Docs file, and readers get the same card or inline frame as an
  HTML page with a marked link. In the web editor the link dialog offers
  "Show as embed" or "Keep as link" for an address Agnes can embed, and a
  marked link carries a small "embed" chip. Publishing from the editor now
  reports when a Google embed will only show as a link, like the API
  already did for HTML. Behind the `artifact_embeds` switch, off by default.
  `{embed}` right after a link is consumed as the marker even while embeds are
  off, so a page that already had that text right after a link loses it on
  the next publish; write `\{embed}` to keep it as text.
