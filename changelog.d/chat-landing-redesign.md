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
  viewport — **left-aligned**, all of them: the introduction was centred above
  four left-aligned elements, so the page committed to neither axis and the eye
  had no single line to travel down (it also now matches the product's own page
  language, where /library and /agents lead with a left-aligned title). Every
  vertical step is one token from the scale, set in one place; the measured gaps
  were 5 / 40 / 32 / 12 / 10, four of them contributed by four different rules.
  The **suggested questions moved BELOW the composer** and got their relevance
  line back: the composer focuses itself on load, so a page that puts the cursor
  in a field and stacks that field's helpers above it points two ways at once —
  and the line had been `display: none` while its text stayed in the button's
  `aria-label`, which left a screen-reader user hearing "Who can see what? —
  Which groups reach which packages, and who is in them" and a sighted user
  getting four words, in boxes that were consequently 34–63% full. They are a
  two-column grid on the column (one column below 540px) rather than a centred
  wrapping row that always broke 2+2 at four different widths. **An admin's
  four questions were all governance chores** — on the landing page of a
  data-analysis product, under a heading saying "Ask Agnes anything" and over a
  placeholder saying "Try: summarize revenue trends" — so an admin now gets the
  three data starters plus the one governance question that is genuinely theirs.
  The **agent selector** is an outlined control on the composer's left edge
  instead of 12px of bare muted text centred under it — the design system's own
  vocabulary for a state you can change, at a target size that clears WCAG 2.2
  SC 2.5.8 — reads "Agent · <name>" (a robot glyph beside a proper noun left
  "Agnes" reading as the product's name), has an open state distinct from its
  hover with a caret that turns over, animates like its two sibling popovers,
  and **opens on the roomier side and fits it**: the old rule flipped the panel
  up whenever it did not fit down, even when there was less room up there, which
  clipped its first rows off the top of the window once the composer moved up.
  Its rows are one-line so eleven of them stop looking ragged (they were 30.6 /
  45.1 / 58.6px tall), and its role and foot text left the 10px that sat below
  every other size on the page. The composer's placeholder no longer opens by
  repeating the heading four lines above it verbatim, which also stops it being
  clipped mid-word inside the one-row pill on a phone.
### Fixed
- **The chat landing's own "See how {brand} works" link silently burned the
  offer it sits above.** Arriving at `/how-it-works` sets `use_anywhere` on the
  reader's journey row, which is the flag that retires the contextual tools
  offer — so a first-time reader who followed that link out of ordinary
  curiosity permanently retired an offer they had not yet qualified to see and
  now never would. The link is gone (a third copy of a route the rail already
  carries, and the only thing pointing away from the composer inside the
  introduction), and the trust claim beside it is now one specific sentence
  about a self-hosted deployment instead of "Secure. Private. Always in sync."
  — whose third adjective is a promise this product cannot keep, with the proof
  on the same screen in a conversation titled "Why did Tuesday's sync fail?".
- **`?preview=member` showed an admin their own governance questions.** The
  local-dev audience switch is render-only, and it overrode `tables_total` for
  `preview=empty` but never `is_admin` — which is the field the suggested
  questions are chosen from, so the one part of the landing that varies most by
  audience was the one part the switch could not show you. It also offered "What
  would an analyst see?" to the analyst.
- A narrow-viewport rule left over from the one-line chip (`flex-wrap: wrap`
  under 680px) orphaned a suggestion card's glyph onto its own line whenever the
  text did not fit: at 420px one card in four had its title starting 26px left
  of the other three.
- **The suggestion cards had no boundary anyone could see** — a `--ds-surface`
  fill at 60% measured 1.04:1 against the page and a `--ds-border` at 70%
  measured 1.18:1, well under the 3:1 WCAG 1.4.11 asks of a control's edge —
  and then hovered to a full-strength `--ds-primary` border at ~4.2:1, which
  made a hovered *suggestion* the loudest thing on the page, above the composer
  it feeds. They now take the opaque surface and full border `/agents` draws
  its cards with, and the same hover every other "you can change this" control
  in the product uses. Their rows are equal (`grid-auto-rows`) instead of as
  tall as each row's tallest cell — with content-length reason lines, a 72px
  card beside a 56px one was the common case — a long title ellipsizes instead
  of being hard-cut mid-word, and their glyph stops taking `--ds-primary-dark`,
  which is green rather than a shade of primary under `dark` and `navy`.
- The contextual offer's slot rendered as an **empty element** in every state
  with nothing to offer: it held a Jinja `{% if %}` and therefore whitespace, so
  `:empty` and `:not(:empty)` both matched and its block top margin was 26px of
  dead space under the suggestions. And the offer's own line wrapped its whole
  row rather than its text, so at a 388px column one sentence became three
  left-flush pieces 97px tall with both glyphs orphaned.
- **The page had no `<h1>`.** Its title was an `<h2>` at 28px and the
  suggestions label another `<h2>` at 11.5px, with nothing above either.
- The agent panel truncated every one of its role lines — 272px wide inside a
  720px column, with 448px unused — and its **open state read lighter than its
  hover**, on a menu trigger. It also had two internal left edges, a 17px jog
  where a row had no role line, a border at 1.06:1 against the page it floats
  over, and no open animation while both of its sibling popovers had one.

### Added
- **The local-dev preview switch composes.** `?preview=` takes a set now
  (`?preview=empty,member`) and its rows are toggles rather than an exclusive
  list, because the landing varies on three independent things — audience,
  whether the instance has data, whether this reader has asked anything — so
  four exclusive names covered eight states and left the interesting half
  unreachable: a **member's first visit**, and a **member on an instance with
  nothing registered**. A fourth dimension, `tools`, forces the one-time
  "take {brand} to your tools" line back on, which is otherwise gone for good
  on any instance you have used (`use_anywhere` is a milestone and nothing
  un-ticks it). Unknown tokens are dropped rather than half-honoured, `admin`
  names the real view and normalizes away, and the survivors come back in one
  canonical order, so one state has one URL. Still render-only: no authority,
  no grant, no repo read and no journey row is faked or written.

### Removed
- The chat landing's dead hero slot (`#chat-empty-banner`) — an empty `<div>` at
  order 0 carrying a 12px margin above the page's own introduction, left behind
  by the retired Knowledge Layer hero and a short-lived setup card, referenced by
  no script and no test, and fillable by no state.
