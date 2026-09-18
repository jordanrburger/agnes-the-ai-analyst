### Added
- **Issue-thread comments render markdown.** A reply on `/me/issues` or
  `/admin/issues` now shows links, code blocks, inline code, bold, italic and
  lists instead of their raw syntax, and a hint under the reply box says so.
  Both halves of a thread use the same renderer, so the reporter's own
  comment and the reply synced back from a support tracker read the same way.
  Images are deliberately not rendered (attachments are not fetched, so there
  is nothing to show) and links open in a new tab; a link carrying a
  `javascript:`, `data:` or other non-http(s)/mailto destination renders as
  its own source text and never becomes an anchor. The renderer builds the
  DOM node by node (`js/issue_markdown.js`) — these pages still contain no
  `innerHTML`.
