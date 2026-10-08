### Fixed
- **The reply box on `/me/issues` and `/admin/issues` has its Markdown editor
  back.** The React move of both pages had turned it into a plain text box. It
  again has the formatting toolbar (bold, italic, inline code, link, bullet and
  numbered list, quote, code block), the Cmd/Ctrl+B, I and K shortcuts, and
  live formatting that hides the Markdown marks except where the cursor is. It
  also shows a counter against the 8,000-character limit and announces when
  the limit refuses input. Pasting a file still attaches it.
