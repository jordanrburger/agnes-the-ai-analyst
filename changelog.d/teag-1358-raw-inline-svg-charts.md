### Fixed
- **Charts that an answer drew as raw SVG show as charts again in chat.** An answer that holds a
  complete `<svg>` document in its own paragraph (often a matplotlib figure that starts with an XML
  prolog) used to show its markup. Now it renders as a sized chart and is sanitized the same way as a
  fenced `svg` chart. This fixes charts in older conversations too.
