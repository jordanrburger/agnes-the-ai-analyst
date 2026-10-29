### Changed
- **With Home on, one "Ask or search" entry replaces New chat and Search.**
  An "Ask or search ⌘K" field styled like the chat composer sits at the top of
  the sidebar and opens the search box, whose head is now that composer: "+"
  offers the same data file, image, artifact, plugin and previous-upload
  pickers as Home, and the send button asks. The box leads with New chat;
  asking from it now sends the question straight away (before, it opened a
  chat with the words typed in) and keeps the "This artifact: …" context the
  page gives. ⇧⌘O opens the same box. The
  sidebar header is just the logo and the collapse control, the collapsed rail
  and the phone top bar show one icon instead of two, and rows fall into three
  spaced groups: Home and Inbox, then Agents, Artifacts, Apps and Workflows,
  then Decisions, Library and Plugins. Wallet moves from its own row into the
  account menu, and the Activity center row shown with
  `named_browse_destinations` goes (Your activity stays in the account menu).
  With Home off (`features.home_dashboard_enabled`, off by default) the sidebar
  and search keep their current behaviour, except that Workflows now sits right
  after Apps. The New chat icon is now a pencil-on-square everywhere.
- **No duplicate Marketplace row next to Plugins.** With `library.rail_bands`
  and the Plugins page both on, the Marketplace row only opened Plugins
  filtered to what you haven't added and lit Plugins instead of itself; it now
  hides while Plugins is on. Instances that want Marketplace on its own keep it
  as a full page with `named_browse_destinations`. The Library "Data packages"
  row is now in sentence case like the rest of the sidebar.
- **Apps show inside Artifacts by default.**
  `features.artifacts_apps_merged_enabled` now defaults to on where Artifacts
  and data apps are both on; set it to `false` to keep a separate Apps page.
