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
- **A citation's exact name now wins the candidate window ahead of a mere
  substring hit.** The lookup scans `%name%` — a citation may be peeled and a
  stored name rewritten — and then re-checks each candidate on normalized
  equality, so most rows it fetches are rejected. Ordered alphabetically, the
  rejects could spend the whole limit: twenty accessible `A Report draft
  NN.pdf` sort ahead of two real `Report.pdf`, and a citation naming a file
  that plainly exists resolved to nothing. Exact matches on the filename, or
  on the last segment of the stored path, are now ranked first in both
  backends, so the window is spent on the rows that can actually match.
