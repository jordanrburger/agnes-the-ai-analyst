### Added

- **Named browse destinations (opt-in).** A new `named_browse_destinations`
  switch (`instance.named_browse_destinations` / `AGNES_NAMED_BROWSE_DESTINATIONS`,
  default off, admin-editable, live) reorganises the rail around pages a
  non-technical reader recognises by name: Marketplace (`/marketplace`, skills,
  plugins and agent templates under Verified / Community tabs), Data packages
  (`/data-packages`, governed data and recipes), Memory (`/memory`), Library
  (files, outputs and hosted apps only), Agents and Activity center. Each is a
  real page with its own heading, lede and empty state, server-narrowed to its
  own rows, and defaults to card view. The rail itself is flat under the switch:
  search, New chat, Chats, Agents, a divider, Marketplace · Data packages ·
  Memory · Library, a second divider, then Activity center and Admin, with the
  connect link and Report a problem pinned to the bottom — the conversation list
  leaves the rail and lives on the Chats page. Old links keep working in both switch
  states: `/library?section=…` and `?scope=available` redirect to the owning
  destination when the switch is on, and every retired route (`/catalog`,
  `/corporate-memory`, `/marketplace`) lands on the matching page. Off, the rail
  and `/library` render exactly as before; when both are on, this switch wins
  over `rail_library_bands`.
- **Activity center.** `/me/activity` (also reachable as `/activity`) is rebuilt
  around one control model: a single 7 / 30 / 90-day period in the page head
  applies to everything below it (before, the token view was fixed at 30 days
  and the logs were unbounded). It opens with a "Your activity" strip — active
  days, sessions, tools per session, data read, 5/10/20-day milestones, your
  own prompt counts and a sessions-per-day sparkline — then, behind the new
  off-by-default `activity_leaderboard` switch (`instance.activity_leaderboard`
  / `AGNES_ACTIVITY_LEADERBOARD`), an instance-wide "A little friendly
  competition" leaderboard beside a per-team participation panel. The four
  detail views (Sessions · Tokens & cost · Data you read · Workspace syncs)
  live inside one card with their control in its head, each a real URL
  (`?view=`), and the three self-stats reads take an optional `days` filter.
  No panel shows anyone else's prompt text under any switch state.

### Fixed

- **Dark mode kept the retired detail-page layout.** The shared resource-detail
  layout, the paper component skin and the trust markers were scoped to the
  `paper` theme value alone, so a reader on a paper instance who chose dark saw
  every detail page fall back to the old gradient-slab header with a duplicated
  glyph and a collapsed sidebar. Dark mode on a paper instance now carries a
  `paper` theme variant, those sheets follow it, and each resource kind keeps
  its accent from the dark token set. Blue and navy instances are unaffected.
