### Changed
- **Session facets no longer read the whole corpus's cache keys on every tick.** The chat walk now asks the database only for the conversations on the page it is processing, so a tick costs the same on an instance with ten thousand stored facet rows as on one with ten.
