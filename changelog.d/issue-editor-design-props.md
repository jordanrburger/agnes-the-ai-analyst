### Fixed
- **The formatting buttons in the comment box of `/me/issues` and
  `/admin/issues` work, and links and pasted text keep their shape.** The
  toolbar now sits at the top of the box instead of floating over the
  selection, where it was drawn outside the side panel and its buttons did
  nothing. A link typed or pasted as a bare address (`https://x.com/a_b`) is
  sent as written instead of with backslashes added (`a\_b`), so the thread
  links the right page. Plain text pasted into the box is read as Markdown, as
  the thread already reads it: a pasted code block, list or table stays one,
  and a pasted log keeps its lines instead of becoming one paragraph per line.
  To keep a log exactly as copied, paste it inside a code block. A pasted file
  or screenshot still attaches. Underline and text alignment are still offered
  but not kept in the sent comment.
