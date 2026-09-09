### Changed
- **The chat landing stops advertising the two things already on screen, and gets
  quieter the longer you use it.** Two permanent cards closed the page for every
  reader on every visit, and each restated a row the rail carries on *every*
  page: **Set up {brand}** down to the same progress ring and the same fraction
  — except the rail's retires itself at 5/5 while the card carried on forever as
  "Admin overview" — and **Take {brand} to your tools** down to the same label,
  claiming "the same knowledge inside Claude Code, Cursor, VS Code" to readers
  who had not yet asked anything and so had no referent for it. A landing whose
  whole point is the composer was spending its lower half on two controls sitting
  a few hundred pixels to its left. Both cards are deleted rather than shrunk:
  the discoverability they carried was never theirs to carry (the member's
  variant, "See what {brand} knows → Browse the library", went with them —
  the rail's Library row is the second item in its bottom zone). What replaces
  them is the state the product has recorded per user all along and this page
  never read, `user_journey_state`: the **introduction** (the lede and the
  "Secure. Private. Always in sync." line) now renders on a FIRST visit only,
  gated on `first_asked` — self-healing for accounts predating the column, since
  the next message sets it — and the **tools offer** is one quiet line under the
  composer, shown only to someone who *has* asked something and never opened the
  connect page, retiring itself server-side the moment they follow it (arriving
  at `/how-it-works` sets `use_anywhere`). Nothing to dismiss, nothing in
  localStorage: you outgrow it rather than hiding it. An admin on an instance
  with **nothing registered** keeps the one state where a move outranks the
  input, but as a single filled button inside the introduction instead of a card
  above the composer — which also ends the page having two slot orders depending
  on instance state, and a row that visibly moved the first time a table landed.
- **One column, one spine, on the landing.** The page had three measures — a
  1280px intro, a `min(60%, …)` composer that reached ~985px at 1920, and a
  660px band shared by the chips and the cards — so nine elements centred on one
  axis started at four different left edges, which is what made a deliberately
  composed page read as a stack of unrelated blocks. The introduction, the
  suggestions, the composer, the agent selector and the contextual offer now
  resolve to one 720px column and share one left and one right edge at every
  viewport. The suggested questions are a two-column **grid** on that column
  rather than a centred wrapping row (four questions of that length always
  wrapped 2+2 at four different widths, ragged at both ends, directly above the
  page's most-looked-at spot; one column below 560px). The **agent selector** is
  an outlined control on the composer's left edge instead of 12px of bare muted
  text centred under it — the design system's own vocabulary for a state you can
  change, at a target size that clears WCAG 2.2 SC 2.5.8 — and reads "Agent ·
  <name>", since a robot glyph beside a proper noun left "Agnes" reading as the
  product's name. The letterspaced all-caps **"SUGGESTED FOR YOU"** label is
  gone from the page and kept in the accessibility tree: four question-shaped
  buttons directly above a question field do not need a header, and the one
  thing the label claimed is the one thing a reader can neither verify nor act
  on. The composer's placeholder no longer opens by repeating the heading four
  lines above it verbatim, which also stops it being clipped mid-word inside the
  one-row pill on a phone.
### Removed
- The chat landing's dead hero slot (`#chat-empty-banner`) — an empty `<div>` at
  order 0 carrying a 12px margin above the page's own introduction, left behind
  by the retired Knowledge Layer hero and a short-lived setup card, referenced by
  no script and no test, and fillable by no state.
