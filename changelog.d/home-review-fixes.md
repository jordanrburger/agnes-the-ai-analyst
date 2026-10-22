### Fixed
- **Home keeps your arrangement and your place while you change it.** A second
  tab follows changes made in the first instead of overwriting them later; a
  save that lands after a newer one from another device is refused
  (`PUT /api/me/home/layout` takes `if_updated_at` and answers 409
  `layout_conflict`) and the page re-applies its own change on top; failed saves
  retry (2 s, 5 s, 15 s, and when the network returns); edits made before the
  saved layout arrives are kept. The layout API now needs a person's own
  credential and rejects malformed `sections`, `widths` or `order` with 422
  `invalid_layout`.
- **Arranging Home works from the keyboard.** Moving a number tile with the arrow
  keys no longer loses steps or snaps back; a moved section's handle stays in
  view; hiding a section puts focus on its chip and showing it puts focus on its
  handle, both announced, and the toast names the change ("Needs you hidden ·
  Undo") and sits above the arranging bar on phones. Entering Customize no
  longer shifts the header, and Tasks no longer shows as a hidden chip for people
  who can't use it.
- **Home's top lines settle once.** The day line no longer waits on a Needs-you
  source that failed, and its links move focus to the section's heading; the
  starter questions no longer reshuffle after they appear, and a meeting brief
  reads "Brief me for the … meeting". A failed number's "Details" matches the
  "Open artifact" link.
