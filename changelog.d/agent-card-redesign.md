### Changed

- **The agent card is rebuilt around one thing per zone.** The status pill is
  gone from the header — the list is already banded Ready / Drafts, so it
  repeated the band on every card while squeezing the name, which now gets
  the full width and clamps to two lines. A meta line under the name appears
  only when something is not the default: `Owned by Dana`, `Default agent`,
  and the `○ Draft` pill. The footer is three fixed slots on the left — knowledge, tools,
  schedules, each an icon and a number in the glyph the matching builder
  section wears, a zero kept visible but muted, planned surfaces as a fourth
  slot only when there are any — and one action on the right: `Chat →`, or
  `Edit →` on your own draft (Preview stays a tab inside the builder). `web
  chat` is gone from the line: it is true
  of every agent, so it said nothing. Delete
  moves behind the same `⋮` row menu the chat list and the Activity table
  use, and asks before it acts.
