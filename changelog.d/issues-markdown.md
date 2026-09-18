### Added
- **The issue thread on `/me/issues` and `/admin/issues` renders markdown.** A
  report body or a reply now shows links, code blocks, inline code, bold,
  italic and lists instead of their raw syntax, and a one-line hint under the
  reply box says so. One renderer for the whole thread: the reporter's report,
  the reporter's comment and the reply synced back from a support tracker are
  the same words in the same place and read the same way. Images are
  deliberately not rendered (attachments are not fetched, so there is nothing
  to show) and links open in a new tab; a destination that is not http, https,
  mailto or relative — `javascript:`, `data:`, a protocol-relative `//host` or
  its backslash spellings — builds no anchor at all and the source text stands
  where the link would have been. The renderer parses to an AST and builds the
  DOM node by node (`js/issue_markdown.js`), so these pages still contain no
  `innerHTML` and there is no sanitizer blocklist to be incomplete; every scan
  it makes is bounded, because a comment synced from a customer's tracker is
  written by whoever can reach that tracker.
