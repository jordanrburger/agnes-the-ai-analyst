### Added
- **A horizontal navigation bar is available again, as `instance.nav_style: topbar`.**
  The same navigation the left rail renders, laid out as a 56px bar across the
  top — one presentation mode over one template, not a second chrome: the
  destinations, the markup and the scripts are shared, so a page is still built
  and reviewed once. What does not fit the bar is folded rather than
  dropped: the setup progress collapses to its ring, the way the rail's icon
  mode already does, and the conversation history is reached through
  "Chats", which sits in the bar's "…" menu and opens the full list. Default stays `rail`; env
  `AGNES_NAV_STYLE` overrides the YAML, as with `instance.theme`. A guard test
  fails if a new rail zone has no declared placement in the bar, so the two
  modes cannot drift apart silently. Below 1024px the bar is not used — the
  existing mobile rail behaviour applies unchanged.

### Changed
- **The Library says which view you arrived in.** Entering it through a
  recognised filter (the Marketplace and Data Packages entry points, which
  redirect here) now names that view in the heading instead of always reading
  "Library". Arriving without a filter is unchanged.
