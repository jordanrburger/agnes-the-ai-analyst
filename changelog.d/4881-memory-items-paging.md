### Fixed
- **Corporate memory under Improvement lists every item, not only the newest
  200.** The list shows "N of total items" with Load more, the Active and
  Retired tabs show their counts, and search and the Domain and Verification
  filters run on the server over every item (including Failing), so an item
  agents still receive no longer reads as "Nothing matches". `GET
  /api/memory/items` gains `q`, `cursor`, repeatable `domain_id` and
  `verification`, and returns `next_cursor`, `total` and per-filter counts;
  `agnes admin memory items list` says when it shows fewer items than match.
