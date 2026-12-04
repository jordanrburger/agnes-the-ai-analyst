### Added
- **Workflows and Agents can be ordered by when they were created.** Both
  Display menus (the Agents table; the simple agents list keeps Last activity
  and Name) have a Created ordering, newest first (`?sort=created` on
  Workflows, `?order=created` on Agents). The workflow list API
  (`GET /api/workflows`) and the agents index (`GET /api/v1/agents/index`) now
  return each item's `created_at`.

### Changed
- **Every list orders the same way.** Display menus start with the list's own
  default, then the shared orderings in one order with one name each (Name,
  Last edited, Created; Last activity on conversation lists, Added in the
  Library), then the list's own extras. "Recently updated", "Recently
  changed", "Recently added", "Recent activity", "Newest first", "Title" and
  "Status, then name" are renamed to match; Decisions orders by Decided, the
  date it actually sorts by. Artifacts lists Name before Created. The rule is in the patterns README
  and a test keeps every list on it.
- **Reverse orderings are gone from user lists.** Chats no longer offers
  Oldest activity, and the Library and Catalog no longer offer Oldest first or
  the Z–A versions of Name, Owner and Sharing. The semantic layer's A → Z /
  Z → A picker is gone; definitions always list A–Z. Old links that asked for one
  open in the list's default order. Event feeds (notifications, comments,
  tokens) and admin inventories keep both directions.
- **Cards show the creation date while a list is ordered by Created.** On
  Workflows, Artifacts and Apps the date under each card reads "Created 2 days
  ago" in that ordering, so the dates follow the order of the cards; every
  other ordering keeps the last-edited date.
