### Added
- **Filter artifact review comments by person.** On the review page a People
  button (shown when at least two people have commented) filters the thread
  list to the threads chosen people wrote or replied to, with search, a Me
  shortcut, removable chips and Clear filters; clicking an author's name does
  the same. A status filter sits beside it, and the in-document highlights
  follow both. The comments payload gains a per-artifact pseudonymous
  `author_key` and a `mine` flag on replies.
