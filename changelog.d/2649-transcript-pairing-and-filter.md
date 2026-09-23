### Changed
- **A tool call and its result are now one card in the session transcript
  viewer**, call on top and output beneath, instead of two cards pushed apart
  by whatever ran between them (a turn with parallel calls emits every call
  before any result, so the pair was rarely adjacent). The measured
  call-to-result duration moves onto that card, and the call↔result jump
  links it replaces are gone. Nothing is dropped for lack of a partner: a call
  with no result is labeled `no result` (an interrupted session — the most
  interesting card in the file), and a result whose call is missing is labeled
  `orphan result` (a truncated JSONL). `#ev-N` permalinks shared before this
  change still resolve, including one pointing at a result that now shares its
  call's card.

### Added
- **A view filter on the session transcript viewer** — All / Conversation /
  Tools — for reading a conversation without its tool traffic. Each segment
  carries its own count, an active filter states what it is hiding and that
  the header's tallies still cover the whole session, and the choice rides in
  the URL (`?view=conversation`) so a filtered link is shareable and composes
  with an `#ev-N` permalink. Navigating to a card the current view hides —
  via "Next error", or a deep link — widens the view rather than scrolling to
  something invisible.
