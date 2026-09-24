### Added

- **Named browse destinations (opt-in).** A new `named_browse_destinations`
  switch (`instance.named_browse_destinations` / `AGNES_NAMED_BROWSE_DESTINATIONS`,
  default off, admin-editable, live) reorganises the rail around pages a
  non-technical reader recognises by name: Marketplace (`/marketplace`, skills,
  plugins and agent templates under Verified / Community tabs — a search or
  filter counts its matches on both tabs, and an empty tab offers the other
  one when that is where the answer is), Data packages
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
  and the logs were unbounded). "Your activity" opens with four numbers that
  each say what they mean — active days, sessions, tools explored, data read —
  and a "Make it a habit" strip with 5/10/20-day milestones; then "Your rhythm"
  (sessions per day, every bar answers on hover), "Your go-to toolkit" (the
  tools and tables your sessions used most, from the usage processor's event
  rows and your own query audit trail), "Your prompts" (counts and a daily
  trend) and "Tokens & cost" (the period's total, estimated cost and the four
  token kinds, with a link into the full breakdown). Behind the new
  off-by-default `activity_leaderboard` switch (`instance.activity_leaderboard`
  / `AGNES_ACTIVITY_LEADERBOARD`), "A little friendly competition" — a top-10
  by active days with podium ranks, initials and the person's team, your own
  row always present — sits beside "Better together", a per-team participation
  panel. The four detail views (Sessions · Tokens & cost · Data you read ·
  Workspace syncs) live inside one card with their control in its head, each a
  real URL (`?view=`), and the three self-stats reads take an optional `days`
  filter. No panel shows anyone else's prompt text under any switch state.

### Changed

- **`GET /api/me/stats/tokens` answers for one period.** Its totals, by-model
  split and top sessions used to be lifetime figures beside a `days`-windowed
  daily series; every block now covers the same last-`days` window (default
  30, unchanged), so the Activity center's "Tokens & cost" summary agrees with
  the chart under it. `GET /api/me/stats/sync` filters on the caller and the
  sync actions in the repository (with the same keyset cursor as `/queries`)
  instead of scanning the newest 50 workspace-wide rows, so a member's own
  syncs no longer fall off the page behind other people's, and the record
  view pages through them 50 at a time; both surfaces and the strip share
  one calendar-day window boundary. An uploaded session the usage processor
  has not indexed yet carries its upload time as a UTC instant on every
  server timezone, and the strip reports it as waiting rather than calling
  the period empty.
- **Welcome tour follows the redesign.** The newcomer walkthrough's cards read
  the switch: under it, the Library card (a first-time reader's Library is
  empty) gives way to a Marketplace card and a Data packages card, ringing the
  rail rows that hold what a newcomer came for; "add it to your agents" is
  taught on Marketplace, where a newcomer actually has something to add; and
  the Add card no longer claims the Library menu builds skills — that is Marketplace's "+ Build". In both states
  the tour now uses the product's own words — "Add to my agents", "Agents use
  it", "Take Agnes to your tools" — instead of "stack" and labels that no
  longer exist. The one-card skill-builder tour is removed: nothing linked to
  it any more, so it could never launch.

### Fixed

- **The welcome tour never started for a real newcomer.** Its "is this a
  newcomer" check counted every checklist step, including "Take Agnes to
  your tools", which is marked by merely landing on How it works — where a
  first visit to `/` lands. The gate now ignores that one landing-earned step,
  so the unattended tour fires on a new account's first visit to chat.
- **Under the named-destinations rail, a reader without a chat grant lost the
  Agents row** and saw a stray divider at the top of the rail; Agents now has
  its own zone there and the divider only draws under something.
- **The tour's Share step vanished in card view.** It looked for the sharing
  badge on table rows, which the card view hides, so under the switch (card
  view by default) the step was silently dropped. Cards' editable sharing
  control is now an anchor too.

- **Dark mode kept the retired detail-page layout.** The shared resource-detail
  layout, the paper component skin and the trust markers were scoped to the
  `paper` theme value alone, so a reader on a paper instance who chose dark saw
  every detail page fall back to the old gradient-slab header with a duplicated
  glyph and a collapsed sidebar. Dark mode on a paper instance now carries a
  `paper` theme variant, those sheets follow it, and each resource kind keeps
  its accent from the dark token set. Blue and navy instances are unaffected.
