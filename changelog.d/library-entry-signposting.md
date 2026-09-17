### Fixed

- The Library's acquisition entry (`?scope=available`) no longer opens on a tab
  with nothing to add. It opened on Knowledge unconditionally, so an instance
  whose addable items were all Capabilities greeted the reader with "Nothing
  matches these filters — 0 of 68 items" on what is the product's front door.
  The rescue is deliberately narrow: an explicit `?tab=` or `?section=` still
  wins, and a reader whose tab has something to show is never moved.
- The Library's named sections head themselves with their own name. Arriving
  via `?section=data_package` or `?section=memory_domain` kept the generic
  "Library" heading, so clicking one name landed on a page called something
  else, with the chrome of the page before it.
- Example questions and the "Ask" button on detail pages, and "Start a chat" on
  the how-it-works page, render only where web chat is actually reachable
  (`can_chat` — the same predicate the rail uses). With chat off they were
  primary-looking buttons that silently bounced the reader to
  `/how-it-works#connect`. The questions themselves stay, as plain text: they
  are useful prompts to copy even with no web chat.

### Changed

- The Library's two entry ledes say what the reader can do instead of
  describing the page's own implementation. Both ended "— a filtered view of
  Library, not a separate page", which answers an internal design argument
  rather than a reader's question, and reads as an apology for something having
  been removed.
- `/apps` sends callers to the Apps band rather than to Files. Apps only lived
  in Files before they got a band of their own; the stale redirect was
  invisible while the page named nothing, and misleading the moment it names
  the entry the reader came through. The detail-page back link follows.
- The how-it-works page no longer describes web chat as available on an
  instance where it is switched off. Gating the links left the surrounding
  claims — "Ask in chat", "chat above already works" and "everything you are
  granted is reachable in chat here" — telling the reader a route was live
  that the page itself cannot open. Each keeps its non-chat form, so the
  guidance is narrowed rather than removed.
- The home page no longer promises a "flea market" by that name; the shelf it
  refers to is described as community-published items, matching what the
  interface actually calls them.
