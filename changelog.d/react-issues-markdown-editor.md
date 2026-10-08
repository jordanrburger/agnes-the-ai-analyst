### Fixed
- **The reply box on `/me/issues` and `/admin/issues` formats comments
  again.** The React move of both pages had turned it into a plain text box.
  It is now the design system's Markdown editor: the formatting shows as you
  write, selecting text offers a toolbar (bold, italic, code, link, headings,
  lists, quote, code block), Markdown you type is applied, and Cmd/Ctrl+Enter
  sends. A counter shows use of the 8,000-character limit, and a longer
  comment cannot be sent. Pasting a file still attaches it.
