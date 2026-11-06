### Added
- **Memory in Knowledge lists memory items, not areas.** With the `knowledge` switch on,
  `/knowledge/memory` shows the items that reach you, grouped as In use (open) and History
  (folded: retired items and the ones you dismissed). Curators also see every item in the areas
  they curate, and admins see everything. Search, Filter (Status, Area, Mark) and Display
  (group by Status or Area, sort by recently updated or name) work like the other tabs, and
  Group by Area adds an "Open area page" link to each area.
- **Memory items carry the shared marks.** Conflict (disputed items), Out of date (failing
  checks) and Checked (verified). Ordinary unreviewed items stay unmarked.
- **A memory item opens in the side panel** (the selection is in the URL as `sel`) with its
  statement, area, where it came from, status ("Verified on 3 Oct", "Disputed: conflicts with
  …") and, when a company decision retires it and you can see that decision, "Settled by" with
  a link to it. A conflict shows the other side. Members get Dismiss for me and Restore;
  curators and admins get Resolve or Review in Improvement and Retire; everyone gets Ask Agnes
  about it. Curators and admins with a conflict or a proposal to decide get a "Needs my action"
  filter.
- `GET /api/knowledge/memory-items` (behind the `knowledge` switch, 404 while off) returns the
  memory items the caller sees in Knowledge, with area names, conflict partners, the settling
  decision and the reviewer's open proposal. It reads through the memory reader per role, so a
  member never gets an item that does not reach them.
