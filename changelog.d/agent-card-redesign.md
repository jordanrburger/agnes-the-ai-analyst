### Changed

- **The agent card is rebuilt around one thing per zone.** The status pill is
  gone from the header — the list is already banded Ready / Drafts, so it
  repeated the band on every card while squeezing the name, which now gets
  the full width and clamps to two lines. A meta line under the name appears
  only when something is not the default: `Owned by Dana`, `Default agent`,
  `Draft`. The footer is facts on the left — only the non-zero ones
  (`3 schedules · 2 tools`), never `0 knowledge · 0 tools · web chat` — and
  one action on the right: `Chat →`, or `Preview →` on your own draft. Delete
  moves behind the same `⋮` row menu the chat list and the Activity table
  use, and asks before it acts.
