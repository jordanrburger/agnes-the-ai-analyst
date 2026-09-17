### Fixed
- **A document citation matching more than one accessible file now lists them
  instead of rendering a dead label.** `document:` citations resolved to a
  clickable link only when a filename matched exactly one accessible file —
  on a corpus where a deliverable is routinely filed in several places (a
  working copy, a shared copy, a reference copy), the more canonical a
  document, the more copies it has, and the less likely its citation ever
  resolved. The citation panel now tells the two no-link cases apart: nothing
  matches ("No file you can open matches this citation — nothing here is
  named that") versus several accessible files matching by name, which lists
  every one with its collection and path so the reader can open the one the
  answer meant, rather than a message that claimed nothing matched when
  several did.
