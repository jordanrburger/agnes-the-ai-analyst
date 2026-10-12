### Fixed
- **The formatting toolbar in the comment box of `/me/issues` and
  `/admin/issues` works, and links and pasted text keep their shape.** The
  toolbar now sits at the top of the box instead of floating over the
  selection, where it was drawn outside the side panel and its buttons did
  nothing. A link typed or pasted as a bare address (`https://x.com/a_b`) is
  sent as written instead of with backslashes added (`a\_b`), so the thread
  and the support ticket link the right page. Plain text pasted into the box
  is read as Markdown: a pasted code block, list, table, log or stack trace
  arrives as it was copied instead of one paragraph per line. A pasted file or
  screenshot still attaches.
