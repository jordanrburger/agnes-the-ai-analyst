### Fixed
- **Finding an owner's artifacts on `/artifacts` no longer means guessing.**
  Typing part of a name or email into the search box ("rena", "masek")
  now suggests matching owners (case- and accent-insensitive), and picking
  one applies the exact owner filter, keeping the current view and other
  filters. Only owners of artifacts you can already see are suggested, and
  an empty search result or an active owner filter never hides them.
  Without JavaScript, a search that names an owner offers "Show only
  artifacts owned by …" links instead. The Owner column is wider and shows
  the full name instead of cutting it off, and the owner filter chip names
  the owner whenever you can see their artifacts.
